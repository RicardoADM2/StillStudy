from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from .cloud_sync import push_cloud_heartbeat, register_cloud_contract
from .database import Database
from .dispatcher import dispatch_contract_failure
from .ml_judge import BROWSER_EXES, StudyMLJudge
from .models import (
    AppConfig,
    BrowserTelemetry,
    ContractRecord,
    EvaluationSample,
    LockContractRequest,
    utc_now,
    utc_now_iso,
)
from .sensors import (
    ScreenSample,
    ScreenSensor,
    WebcamSample,
    WebcamSensor,
    get_foreground_window,
    get_idle_seconds,
)


class StudyEngine:
    """Core monitor loop, monotonic anti-clock-tamper watchdog, and deadline dispatcher."""

    def __init__(
        self,
        db: Database,
        judge: StudyMLJudge,
        *,
        screen_sensor: ScreenSensor | None = None,
        webcam_sensor: WebcamSensor | None = None,
        foreground_fn: Callable[[], tuple[str, str]] = get_foreground_window,
        idle_fn: Callable[[], float] = get_idle_seconds,
        wall_time_fn: Callable[[], datetime] = utc_now,
        monotonic_fn: Callable[[], float] = time.monotonic,
        dispatcher_fn: Callable[[AppConfig, ContractRecord], tuple[str, list[Any]]] = dispatch_contract_failure,
        register_cloud_fn: Callable[[Any, ContractRecord], tuple[bool, str]] = register_cloud_contract,
        heartbeat_cloud_fn: Callable[[Any, ContractRecord], tuple[bool, str]] = push_cloud_heartbeat,
    ) -> None:
        self.db = db
        self.judge = judge
        self.screen_sensor = screen_sensor or ScreenSensor()
        self.webcam_sensor = webcam_sensor or WebcamSensor()
        self.foreground_fn = foreground_fn
        self.idle_fn = idle_fn
        self.wall_time_fn = wall_time_fn
        self.monotonic_fn = monotonic_fn
        self.dispatcher_fn = dispatcher_fn
        self.register_cloud_fn = register_cloud_fn
        self.heartbeat_cloud_fn = heartbeat_cloud_fn

        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

        self._browser_telemetry: BrowserTelemetry | None = None
        self.latest_eval: EvaluationSample | None = None
        self._last_webcam_check_mono: float = -9999.0
        self._last_webcam_sample: WebcamSample | None = None
        self._last_tick_mono: float | None = None
        self._last_heartbeat_mono: float = -9999.0
        self.last_dispatched_message: str = ""

        # Check immediately on startup if a previously locked contract expired while app was closed
        self._process_contract_expiry_on_boot()

    def _process_contract_expiry_on_boot(self) -> None:
        active = self.db.get_active_contract()
        if not active:
            return
        now = self.wall_time_fn()
        deadline = datetime.fromisoformat(active.deadline_at_utc)
        if now >= deadline:
            self._finalize_failure(active, self.db.load_config())

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._last_tick_mono = self.monotonic_fn()
        self._thread = threading.Thread(target=self._run_loop, name="stillstudy-engine", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3.0)

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            cfg = self.db.load_config()
            try:
                self.tick()
            except Exception as exc:
                # Never allow the watchdog loop to die silently
                print(f"[StillStudy engine error] {exc}")
            self._stop_event.wait(timeout=max(2.0, float(cfg.poll_interval_seconds)))

    def ingest_browser_telemetry(self, telemetry: BrowserTelemetry) -> None:
        telemetry.received_at_epoch = time.time()
        with self._lock:
            self._browser_telemetry = telemetry

    def get_fresh_browser_telemetry(self, max_age_seconds: float = 15.0) -> BrowserTelemetry | None:
        with self._lock:
            if self._browser_telemetry is None:
                return None
            if (time.time() - self._browser_telemetry.received_at_epoch) > max_age_seconds:
                return None
            return self._browser_telemetry

    def is_extension_connected(self) -> bool:
        return self.get_fresh_browser_telemetry() is not None

    def effective_remaining_seconds(self, contract: ContractRecord) -> float:
        """Anti-clock-tamper remaining time: uses the stricter of wall clock and monotonic clock."""
        now_wall = self.wall_time_fn()
        deadline = datetime.fromisoformat(contract.deadline_at_utc)
        wall_remaining = (deadline - now_wall).total_seconds()

        now_mono = self.monotonic_fn()
        # Handle process restart where monotonic clock resets below monotonic_start
        if now_mono >= contract.monotonic_start:
            mono_elapsed = now_mono - contract.monotonic_start
            mono_remaining = contract.monotonic_deadline_offset - mono_elapsed
            return min(wall_remaining, mono_remaining)
        return wall_remaining

    def lock_contract(self, req: LockContractRequest) -> ContractRecord:
        cfg = self.db.load_config()
        enabled_recipients = [r for r in cfg.recipients if r.enabled]
        if not req.dry_run_only and not enabled_recipients:
            raise ValueError(
                "Add and enable at least one WhatsApp group or contact before locking (or enable Dry-Run mode)."
            )

        now_wall = self.wall_time_fn()
        window_seconds = max(60.0, req.window_hours * 3600.0) if not req.dry_run_only else max(5.0, req.window_hours * 3600.0)
        target_seconds = max(5.0 if req.dry_run_only else 60.0, req.target_hours * 3600.0)
        deadline_wall = now_wall + timedelta(seconds=window_seconds)
        now_mono = self.monotonic_fn()

        contract = ContractRecord(
            subject=req.subject.strip(),
            target_seconds=target_seconds,
            started_at_utc=now_wall.isoformat(),
            deadline_at_utc=deadline_wall.isoformat(),
            monotonic_start=now_mono,
            monotonic_deadline_offset=window_seconds,
            tracking_mode=req.tracking_mode or cfg.tracking_mode,
            recipients_snapshot=enabled_recipients,
            message_template_snapshot=cfg.message_template,
            dry_run_only=req.dry_run_only,
        )
        created = self.db.create_contract(contract)

        # Register remote dead-man's switch if configured
        ok, detail = self.register_cloud_fn(cfg.cloud_switch, created)
        created.cloud_registered = ok
        created.cloud_error = "" if ok else detail
        self.db.update_contract(created)

        self._last_tick_mono = now_mono
        self._last_heartbeat_mono = now_mono
        return created

    def _finalize_failure(self, contract: ContractRecord, cfg: AppConfig) -> None:
        msg, results = self.dispatcher_fn(cfg, contract)
        self.last_dispatched_message = msg
        contract.status = "FAILED"
        contract.completed_at_utc = utc_now_iso()
        contract.dispatch_results = [
            r.model_dump() if hasattr(r, "model_dump") else dict(r) for r in results
        ]
        self.db.update_contract(contract)
        try:
            self.heartbeat_cloud_fn(cfg.cloud_switch, contract)
        except Exception:
            pass

    def _finalize_passed(self, contract: ContractRecord, cfg: AppConfig) -> None:
        contract.status = "PASSED"
        contract.completed_at_utc = utc_now_iso()
        self.db.update_contract(contract)
        try:
            self.heartbeat_cloud_fn(cfg.cloud_switch, contract)
        except Exception:
            pass

    def tick(self, *, dt_override: float | None = None, allow_vision: bool = True) -> EvaluationSample:
        with self._lock:
            cfg = self.db.load_config()
            active = self.db.get_active_contract()
            now_mono = self.monotonic_fn()

            if dt_override is not None:
                dt = max(0.0, dt_override)
            elif self._last_tick_mono is None:
                dt = float(cfg.poll_interval_seconds)
            else:
                dt = max(0.0, min(60.0, now_mono - self._last_tick_mono))
            self._last_tick_mono = now_mono

            # First check if active contract already expired before adding new study seconds
            if active is not None:
                if self.effective_remaining_seconds(active) <= 0.0:
                    if active.verified_study_seconds >= active.target_seconds:
                        self._finalize_passed(active, cfg)
                    else:
                        self._finalize_failure(active, cfg)
                    return self.latest_eval or EvaluationSample(reason="deadline reached")

            app_name, window_title = self.foreground_fn()
            idle_seconds = self.idle_fn()
            browser = self.get_fresh_browser_telemetry()

            # Combine OS idle time with active browser page interaction timestamp if fresher
            if browser is not None and browser.last_interaction_ms > 0 and app_name.lower() in BROWSER_EXES:
                browser_idle = max(0.0, (time.time() * 1000.0 - browser.last_interaction_ms) / 1000.0)
                idle_seconds = min(idle_seconds, browser_idle)

            include_jpeg = bool(cfg.vision.enabled and cfg.vision.provider != "none" and cfg.vision.api_key.strip())
            screen_sample: ScreenSample = self.screen_sensor.capture(include_jpeg=include_jpeg)

            tracking_mode = active.tracking_mode if active is not None else cfg.tracking_mode
            webcam_sample: WebcamSample | None = None
            if tracking_mode == "screen_and_webcam":
                if (now_mono - self._last_webcam_check_mono) >= cfg.webcam_check_interval_seconds or self._last_webcam_sample is None:
                    self._last_webcam_check_mono = now_mono
                    self._last_webcam_sample = self.webcam_sensor.capture(include_jpeg=include_jpeg)
                webcam_sample = self._last_webcam_sample

            sample = self.judge.evaluate(
                config=cfg,
                app_name=app_name,
                window_title=window_title,
                browser=browser,
                idle_seconds=idle_seconds,
                screen=screen_sample,
                webcam=webcam_sample,
                tracking_mode=tracking_mode,
                allow_vision=allow_vision,
            )
            self.latest_eval = sample

            if active is not None:
                if sample.is_studying:
                    active.verified_study_seconds += dt
                    if sample.credit_mode == "WEBCAM_DESK":
                        active.desk_study_seconds += dt
                else:
                    active.distracted_seconds += dt
                    key = sample.distraction_source or "unknown"
                    active.distraction_ledger[key] = active.distraction_ledger.get(key, 0.0) + dt

                self.db.append_audit(active.id, sample)

                if active.verified_study_seconds >= active.target_seconds:
                    self._finalize_passed(active, cfg)
                elif self.effective_remaining_seconds(active) <= 0.0:
                    self._finalize_failure(active, cfg)
                else:
                    self.db.update_contract(active)
                    if active.cloud_registered and (now_mono - self._last_heartbeat_mono) >= 30.0:
                        self._last_heartbeat_mono = now_mono
                        self.heartbeat_cloud_fn(cfg.cloud_switch, active)

            return sample
