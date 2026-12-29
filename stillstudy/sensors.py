from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import io
import os
import sys
import threading
import time
from dataclasses import dataclass
from typing import Any


@dataclass
class ScreenSample:
    available: bool = False
    jpeg_bytes: bytes = b""
    screen_delta: float = 0.0
    edge_density: float = 0.0
    gray_small: Any = None


@dataclass
class WebcamSample:
    available: bool = False
    face_detected: bool = False
    face_count: int = 0
    eye_count: int = 0
    desk_motion: float = 0.0
    brightness: float = 0.0
    present_prob: float = 0.0
    desk_prob: float = 0.0
    jpeg_bytes: bytes = b""
    annotated_jpeg: bytes = b""
    gray_small: Any = None
    error: str = ""


def _is_windows() -> bool:
    return sys.platform == "win32"


if _is_windows():
    class _LASTINPUTINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.UINT),
            ("dwTime", wintypes.DWORD),
        ]


def get_foreground_window() -> tuple[str, str]:
    """Return (exe_name_lower, window_title) of the currently focused desktop window."""
    if not _is_windows():
        return ("", "")
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return ("", "")

        length = user32.GetWindowTextLengthW(hwnd)
        title = ""
        if length > 0:
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.strip()

        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        exe_name = ""
        if pid.value:
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
            if handle:
                try:
                    path_buf = ctypes.create_unicode_buffer(1024)
                    size = wintypes.DWORD(1024)
                    if kernel32.QueryFullProcessImageNameW(handle, 0, path_buf, ctypes.byref(size)):
                        exe_name = os.path.basename(path_buf.value).lower()
                finally:
                    kernel32.CloseHandle(handle)
        return (exe_name, title)
    except Exception:
        return ("", "")


def get_idle_seconds() -> float:
    """Return seconds since last system-wide keyboard/mouse input (safe 32-bit wrap handling)."""
    if not _is_windows():
        return 0.0
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        lii = _LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(_LASTINPUTINFO)
        if not user32.GetLastInputInfo(ctypes.byref(lii)):
            return 0.0
        tick32 = kernel32.GetTickCount() & 0xFFFFFFFF
        elapsed_ms = (tick32 - lii.dwTime) & 0xFFFFFFFF
        return max(0.0, elapsed_ms / 1000.0)
    except Exception:
        return 0.0


class ScreenSensor:
    """In-memory primary monitor capture + change/edge metrics. Never writes screenshots to disk."""

    def __init__(self) -> None:
        self._prev_gray: Any = None

    def capture(self, include_jpeg: bool = False) -> ScreenSample:
        try:
            import mss
            import numpy as np
            from PIL import Image
        except Exception:
            return ScreenSample(available=False)

        try:
            mss_cls = getattr(mss, "MSS", mss.mss)
            with mss_cls() as sct:
                monitor = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
                raw = sct.grab(monitor)
                img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")

            tiny = img.convert("L").resize((160, 90))
            arr = np.asarray(tiny, dtype=np.float32)

            if self._prev_gray is not None and self._prev_gray.shape == arr.shape:
                screen_delta = float(np.mean(np.abs(arr - self._prev_gray)))
            else:
                screen_delta = 0.0
            self._prev_gray = arr

            gx = np.abs(np.diff(arr, axis=1))
            gy = np.abs(np.diff(arr, axis=0))
            edge_density = float((np.mean(gx) + np.mean(gy)) * 0.5)

            jpeg_bytes = b""
            if include_jpeg:
                max_w = 960
                if img.width > max_w:
                    scale = max_w / float(img.width)
                    resized = img.resize((max_w, max(1, int(img.height * scale))))
                else:
                    resized = img
                buf = io.BytesIO()
                resized.save(buf, format="JPEG", quality=68, optimize=True)
                jpeg_bytes = buf.getvalue()

            return ScreenSample(
                available=True,
                jpeg_bytes=jpeg_bytes,
                screen_delta=round(screen_delta, 2),
                edge_density=round(edge_density, 2),
                gray_small=arr,
            )
        except Exception:
            return ScreenSample(available=False)


class WebcamSensor:
    """Thread-safe webcam desk-presence sensor supporting single-burst monitoring and smooth Lab live streaming."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._prev_gray: Any = None
        self._prev_lab_gray: Any = None
        self._frontal_cascade: Any = None
        self._profile_cascade: Any = None
        self._eye_cascade: Any = None
        self._cascades_loaded = False
        self._lab_cap: Any = None
        self._lab_last_ts: float = 0.0
        self._lab_watchdog_stop = threading.Event()
        self._lab_watchdog_thread: threading.Thread | None = None

    def _ensure_cascades(self, cv2: Any) -> None:
        if self._cascades_loaded:
            return
        try:
            base = cv2.data.haarcascades
            self._frontal_cascade = cv2.CascadeClassifier(
                os.path.join(base, "haarcascade_frontalface_default.xml")
            )
            self._profile_cascade = cv2.CascadeClassifier(
                os.path.join(base, "haarcascade_profileface.xml")
            )
            self._eye_cascade = cv2.CascadeClassifier(
                os.path.join(base, "haarcascade_eye.xml")
            )
        finally:
            self._cascades_loaded = True

    def _open_camera(self, cv2: Any, camera_index: int = 0) -> Any:
        if _is_windows():
            cap = cv2.VideoCapture(camera_index, cv2.CAP_DSHOW)
            if cap and cap.isOpened():
                return cap
            if cap:
                cap.release()
        return cv2.VideoCapture(camera_index)

    def _start_lab_watchdog(self) -> None:
        if self._lab_watchdog_thread and self._lab_watchdog_thread.is_alive():
            return
        self._lab_watchdog_stop.clear()

        def _watch() -> None:
            while not self._lab_watchdog_stop.is_set():
                time.sleep(1.0)
                with self._lock:
                    if self._lab_cap is None:
                        return
                    if (time.monotonic() - self._lab_last_ts) > 4.5:
                        try:
                            self._lab_cap.release()
                        except Exception:
                            pass
                        self._lab_cap = None
                        self._prev_lab_gray = None
                        return

        self._lab_watchdog_thread = threading.Thread(
            target=_watch, name="stillstudy-cam-watchdog", daemon=True
        )
        self._lab_watchdog_thread.start()

    def release_lab(self) -> None:
        """Immediately release persistent Lab webcam handle."""
        with self._lock:
            if self._lab_cap is not None:
                try:
                    self._lab_cap.release()
                except Exception:
                    pass
                self._lab_cap = None
            self._prev_lab_gray = None

    def _analyze_frame(
        self,
        cv2: Any,
        np: Any,
        frame: Any,
        prev_lower: Any,
        *,
        include_jpeg: bool = False,
        annotate: bool = False,
    ) -> tuple[WebcamSample, Any]:
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        brightness = float(np.mean(gray))
        small = cv2.resize(gray, (160, 120)).astype(np.float32)

        # Desk motion across lower 65% where hands/notebook/torso move
        lower_curr = small[42:, :]
        if prev_lower is not None and prev_lower.shape == lower_curr.shape:
            desk_motion = float(np.mean(np.abs(lower_curr - prev_lower)))
        else:
            desk_motion = 0.0

        # Subtle structural foreground cue across center frame
        center_roi = small[20:105, 35:125]
        gx = np.abs(np.diff(center_roi, axis=1))
        gy = np.abs(np.diff(center_roi, axis=0))
        center_edge = float((np.mean(gx) + np.mean(gy)) * 0.5)

        self._ensure_cascades(cv2)
        face_boxes: list[tuple[int, int, int, int]] = []
        eye_boxes: list[tuple[int, int, int, int]] = []
        if brightness > 15.0:
            if self._frontal_cascade is not None and not self._frontal_cascade.empty():
                faces = self._frontal_cascade.detectMultiScale(
                    gray, scaleFactor=1.15, minNeighbors=4, minSize=(48, 48)
                )
                for (x, y, w, h) in faces:
                    face_boxes.append((int(x), int(y), int(w), int(h)))
            if not face_boxes and self._profile_cascade is not None and not self._profile_cascade.empty():
                profiles = self._profile_cascade.detectMultiScale(
                    gray, scaleFactor=1.15, minNeighbors=4, minSize=(48, 48)
                )
                for (x, y, w, h) in profiles:
                    face_boxes.append((int(x), int(y), int(w), int(h)))

            if face_boxes and self._eye_cascade is not None and not self._eye_cascade.empty():
                for (fx, fy, fw, fh) in face_boxes[:2]:
                    roi_gray = gray[fy : fy + int(fh * 0.6), fx : fx + fw]
                    eyes = self._eye_cascade.detectMultiScale(
                        roi_gray, scaleFactor=1.12, minNeighbors=5, minSize=(14, 14)
                    )
                    for (ex, ey, ew, eh) in eyes[:2]:
                        eye_boxes.append((fx + int(ex), fy + int(ey), int(ew), int(eh)))

        face_count = len(face_boxes)
        eye_count = len(eye_boxes)
        face_detected = face_count > 0

        # Continuous calibrated vision probabilities
        if brightness <= 15.0:
            present_prob = 0.0
            desk_prob = 0.0
        else:
            bright_factor = min(1.0, max(0.0, (brightness - 15.0) / 45.0))
            motion_score = min(1.0, desk_motion / 10.0)
            edge_score = min(1.0, max(0.0, (center_edge - 4.0) / 14.0))
            face_score = 0.62 if face_detected else 0.0
            eye_score = 0.16 if eye_count >= 1 else 0.0
            if eye_count >= 2:
                eye_score = 0.24

            present_prob = min(0.99, max(0.01, (face_score + eye_score + 0.35 * motion_score + 0.14 * edge_score) * bright_factor))
            # Desk study rewards face+eyes looking at monitor or active desk motion/writing
            desk_prob = min(
                0.99,
                max(
                    0.01,
                    (
                        (0.55 if face_detected else 0.0)
                        + (0.18 if eye_count >= 1 else 0.0)
                        + (0.48 * motion_score)
                        + (0.16 * edge_score)
                    )
                    * bright_factor,
                ),
            )

        jpeg_bytes = b""
        if include_jpeg:
            h, w = frame.shape[:2]
            max_w = 512
            if w > max_w:
                scale = max_w / float(w)
                resized = cv2.resize(frame, (max_w, max(1, int(h * scale))))
            else:
                resized = frame
            ok_enc, enc = cv2.imencode(".jpg", resized, [int(cv2.IMWRITE_JPEG_QUALITY), 65])
            if ok_enc:
                jpeg_bytes = enc.tobytes()

        annotated_jpeg = b""
        if annotate:
            canvas = frame.copy()
            h, w = canvas.shape[:2]
            ice = (232, 227, 220)   # #DCE3E8 in BGR
            slate = (132, 123, 110) # #6E7B84 in BGR
            dim = (72, 62, 52)      # subtle hairline BGR

            # Lower 65% DESK ZONE guide box
            dy = int(h * 0.35)
            cv2.rectangle(canvas, (10, dy), (w - 10, h - 10), dim if desk_motion < 4.0 else slate, 1)
            cv2.putText(
                canvas,
                f"DESK ZONE  MOTION={desk_motion:.1f}",
                (18, h - 20),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.45,
                ice if desk_motion >= 4.0 else slate,
                1,
                cv2.LINE_AA,
            )

            # Live motion meter along bottom edge of desk zone
            bar_w = int((w - 36) * min(1.0, desk_motion / 12.0))
            if bar_w > 0:
                cv2.rectangle(canvas, (18, h - 14), (18 + bar_w, h - 11), ice, -1)

            # Face & eye bounding boxes
            for (fx, fy, fw, fh) in face_boxes:
                cv2.rectangle(canvas, (fx, fy), (fx + fw, fy + fh), ice, 2)
                cv2.putText(
                    canvas,
                    f"FACE  EYES:{eye_count}",
                    (fx, max(18, fy - 7)),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.48,
                    ice,
                    1,
                    cv2.LINE_AA,
                )
            for (ex, ey, ew, eh) in eye_boxes:
                cv2.rectangle(canvas, (ex, ey), (ex + ew, ey + eh), slate, 1)

            # Top-left HUD strip
            cv2.rectangle(canvas, (0, 0), (w, 28), (0, 0, 0), -1)
            cv2.putText(
                canvas,
                f"P(VISION)={present_prob*100:4.0f}%   P(DESK)={desk_prob*100:4.0f}%   BRIGHT={brightness:.0f}   FACE={int(face_detected)}",
                (12, 19),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.46,
                ice,
                1,
                cv2.LINE_AA,
            )

            max_w = 640
            if w > max_w:
                scale = max_w / float(w)
                canvas = cv2.resize(canvas, (max_w, max(1, int(h * scale))))
            ok_ann, enc_ann = cv2.imencode(".jpg", canvas, [int(cv2.IMWRITE_JPEG_QUALITY), 72])
            if ok_ann:
                annotated_jpeg = enc_ann.tobytes()

        sample = WebcamSample(
            available=True,
            face_detected=face_detected,
            face_count=face_count,
            eye_count=eye_count,
            desk_motion=round(desk_motion, 2),
            brightness=round(brightness, 1),
            present_prob=round(present_prob, 3),
            desk_prob=round(desk_prob, 3),
            jpeg_bytes=jpeg_bytes,
            annotated_jpeg=annotated_jpeg,
            gray_small=small,
        )
        return sample, lower_curr

    def capture(self, camera_index: int = 0, include_jpeg: bool = False) -> WebcamSample:
        try:
            import cv2
            import numpy as np
        except Exception as exc:
            return WebcamSample(available=False, error=f"opencv unavailable: {exc}")

        with self._lock:
            # If Lab mode already holds the camera open, read from it instead of reopening
            if self._lab_cap is not None and self._lab_cap.isOpened():
                ok, frame = self._lab_cap.read()
                if ok and frame is not None and frame.size > 0:
                    sample, lower = self._analyze_frame(
                        cv2, np, frame, self._prev_gray, include_jpeg=include_jpeg, annotate=False
                    )
                    self._prev_gray = lower
                    return sample

            cap = None
            try:
                cap = self._open_camera(cv2, camera_index)
                if not cap or not cap.isOpened():
                    return WebcamSample(available=False, error="camera unavailable or busy")

                frame = None
                for _ in range(3):
                    ok, frm = cap.read()
                    if ok and frm is not None and frm.size > 0:
                        frame = frm

                if frame is None:
                    return WebcamSample(available=False, error="failed to read camera frame")

                sample, lower = self._analyze_frame(
                    cv2, np, frame, self._prev_gray, include_jpeg=include_jpeg, annotate=False
                )
                self._prev_gray = lower
                return sample
            except Exception as exc:
                return WebcamSample(available=False, error=str(exc))
            finally:
                if cap is not None:
                    try:
                        cap.release()
                    except Exception:
                        pass

    def capture_lab_frame(self, camera_index: int = 0, include_raw_jpeg: bool = False) -> WebcamSample:
        """Capture an annotated live frame for the Vision & ML Lab, keeping the camera open smoothly until released or idle."""
        try:
            import cv2
            import numpy as np
        except Exception as exc:
            return WebcamSample(available=False, error=f"opencv unavailable: {exc}")

        with self._lock:
            try:
                if self._lab_cap is None or not self._lab_cap.isOpened():
                    self._lab_cap = self._open_camera(cv2, camera_index)
                    if not self._lab_cap or not self._lab_cap.isOpened():
                        self._lab_cap = None
                        return WebcamSample(available=False, error="camera unavailable or busy")
                    # Warm up auto-exposure on first open
                    for _ in range(3):
                        self._lab_cap.read()
                    self._start_lab_watchdog()

                self._lab_last_ts = time.monotonic()
                ok, frame = self._lab_cap.read()
                if not ok or frame is None or frame.size == 0:
                    return WebcamSample(available=False, error="failed to read camera frame")

                sample, lower = self._analyze_frame(
                    cv2,
                    np,
                    frame,
                    self._prev_lab_gray,
                    include_jpeg=include_raw_jpeg,
                    annotate=True,
                )
                self._prev_lab_gray = lower
                return sample
            except Exception as exc:
                return WebcamSample(available=False, error=str(exc))
