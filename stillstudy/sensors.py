from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import io
import os
import sys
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
    desk_motion: float = 0.0
    brightness: float = 0.0
    jpeg_bytes: bytes = b""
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

            # Small grayscale array for fast delta + edge-density calculation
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
    """Periodic single-burst webcam desk-presence check. Releases camera immediately after sampling."""

    def __init__(self) -> None:
        self._prev_gray: Any = None
        self._frontal_cascade: Any = None
        self._profile_cascade: Any = None
        self._cascades_loaded = False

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
            self._cascades_loaded = True
        except Exception:
            self._cascades_loaded = True

    def capture(self, camera_index: int = 0, include_jpeg: bool = False) -> WebcamSample:
        try:
            import cv2
            import numpy as np
        except Exception as exc:
            return WebcamSample(available=False, error=f"opencv unavailable: {exc}")

        cap = None
        try:
            if _is_windows():
                cap = cv2.VideoCapture(camera_index, cv2.CAP_DSHOW)
                if not cap or not cap.isOpened():
                    if cap:
                        cap.release()
                    cap = cv2.VideoCapture(camera_index)
            else:
                cap = cv2.VideoCapture(camera_index)

            if not cap or not cap.isOpened():
                return WebcamSample(available=False, error="camera unavailable or busy")

            # Warm up 2 frames so auto-exposure stabilizes
            frame = None
            for _ in range(3):
                ok, frm = cap.read()
                if ok and frm is not None and frm.size > 0:
                    frame = frm

            if frame is None:
                return WebcamSample(available=False, error="failed to read camera frame")

            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            brightness = float(np.mean(gray))
            small = cv2.resize(gray, (160, 120)).astype(np.float32)

            # Focus desk-motion delta on lower 65% where hands/notebook/torso move
            lower_curr = small[42:, :]
            if self._prev_gray is not None and self._prev_gray.shape == lower_curr.shape:
                desk_motion = float(np.mean(np.abs(lower_curr - self._prev_gray)))
            else:
                desk_motion = 0.0
            self._prev_gray = lower_curr

            self._ensure_cascades(cv2)
            face_detected = False
            if brightness > 15.0:
                if self._frontal_cascade is not None and not self._frontal_cascade.empty():
                    faces = self._frontal_cascade.detectMultiScale(
                        gray, scaleFactor=1.15, minNeighbors=4, minSize=(48, 48)
                    )
                    if len(faces) > 0:
                        face_detected = True
                if not face_detected and self._profile_cascade is not None and not self._profile_cascade.empty():
                    profiles = self._profile_cascade.detectMultiScale(
                        gray, scaleFactor=1.15, minNeighbors=4, minSize=(48, 48)
                    )
                    if len(profiles) > 0:
                        face_detected = True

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

            return WebcamSample(
                available=True,
                face_detected=face_detected,
                desk_motion=round(desk_motion, 2),
                brightness=round(brightness, 1),
                jpeg_bytes=jpeg_bytes,
                gray_small=small,
            )
        except Exception as exc:
            return WebcamSample(available=False, error=str(exc))
        finally:
            if cap is not None:
                try:
                    cap.release()
                except Exception:
                    pass
