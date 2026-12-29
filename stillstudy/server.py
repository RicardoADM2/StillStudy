from __future__ import annotations

import base64
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .database import ContractLockedError, Database
from .dispatcher import dispatch_message, render_failure_message
from .engine import StudyEngine
from .ml_judge import StudyMLJudge
from .models import (
    AppConfig,
    BrowserTelemetry,
    DispatchTestRequest,
    FeedbackRequest,
    LockContractRequest,
    PredictRequest,
)
from .sensors import ScreenSample, get_foreground_window, get_idle_seconds


def _merge_masked_secrets(incoming: AppConfig, existing: AppConfig) -> AppConfig:
    """If the UI sent back a masked secret like 'abc...xyz', preserve the real stored secret."""

    def _keep_if_masked(new_val: str, old_val: str) -> str:
        if not new_val:
            return ""
        if new_val == "******" or ("..." in new_val and len(new_val) <= 12):
            return old_val
        return new_val

    incoming.whatsapp.meta_access_token = _keep_if_masked(
        incoming.whatsapp.meta_access_token, existing.whatsapp.meta_access_token
    )
    incoming.whatsapp.bridge_token = _keep_if_masked(
        incoming.whatsapp.bridge_token, existing.whatsapp.bridge_token
    )
    incoming.whatsapp.discord_webhook_url = _keep_if_masked(
        incoming.whatsapp.discord_webhook_url, existing.whatsapp.discord_webhook_url
    )
    incoming.whatsapp.telegram_bot_token = _keep_if_masked(
        incoming.whatsapp.telegram_bot_token, existing.whatsapp.telegram_bot_token
    )
    incoming.vision.api_key = _keep_if_masked(incoming.vision.api_key, existing.vision.api_key)
    incoming.cloud_switch.shared_secret = _keep_if_masked(
        incoming.cloud_switch.shared_secret, existing.cloud_switch.shared_secret
    )
    return incoming


def create_app(
    *,
    db_path: str | Path | None = None,
    model_path: str | Path | None = None,
    start_background_loop: bool = True,
    engine_override: StudyEngine | None = None,
) -> FastAPI:
    root_dir = Path(__file__).resolve().parent.parent
    web_dir = Path(__file__).resolve().parent / "web"

    db = Database(db_path or (root_dir / "data" / "stillstudy.db"))
    judge = StudyMLJudge(model_path or (root_dir / "data" / "study_model.joblib"))
    feedback = db.list_feedback()
    if feedback:
        judge.retrain(feedback)

    engine = engine_override or StudyEngine(db=db, judge=judge)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if start_background_loop:
            engine.start()
        yield
        if start_background_loop:
            engine.stop()

    app = FastAPI(title="StillStudy", version="1.0.0", lifespan=lifespan)
    app.state.db = db
    app.state.judge = judge
    app.state.engine = engine

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],  # Required for local Brave/Edge extension + localhost dashboard
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    if web_dir.exists():
        app.mount("/static", StaticFiles(directory=str(web_dir)), name="static")

    @app.get("/")
    def index():
        idx = web_dir / "index.html"
        if not idx.exists():
            return {"status": "StillStudy API running (UI missing)"}
        return FileResponse(str(idx))

    @app.get("/api/state")
    def get_state() -> dict[str, Any]:
        cfg = db.load_config()
        active = db.get_active_contract()
        history = db.list_contracts(limit=10)
        latest_completed = next((c for c in history if c.status in ("PASSED", "FAILED")), None)

        active_payload = None
        if active is not None:
            active_payload = active.model_dump()
            active_payload["remaining_seconds"] = max(0.0, engine.effective_remaining_seconds(active))
            active_payload["top_distraction"] = active.top_distraction()
            active_payload["hmac_valid"] = db.verify_contract_hmac(active)

        audit = db.recent_audit(limit=40, contract_id=active.id if active else None)
        return {
            "locked": active is not None,
            "config": cfg.masked_dict(),
            "active_contract": active_payload,
            "latest_completed": latest_completed.model_dump() if latest_completed else None,
            "latest_eval": engine.latest_eval.model_dump() if engine.latest_eval else None,
            "extension_connected": engine.is_extension_connected(),
            "ml_training_samples": judge.training_count,
            "feedback_count": len(db.list_feedback()),
            "audit_log": audit,
        }

    @app.put("/api/config")
    def update_config(incoming: AppConfig) -> dict[str, Any]:
        try:
            db.require_unlocked()
            existing = db.load_config()
            merged = _merge_masked_secrets(incoming, existing)
            saved = db.save_config(merged)
            return {"ok": True, "config": saved.masked_dict()}
        except ContractLockedError as exc:
            raise HTTPException(status_code=403, detail={"code": "CONTRACT_LOCKED", "message": str(exc)})

    @app.post("/api/contract/lock")
    def lock_contract(req: LockContractRequest) -> dict[str, Any]:
        try:
            contract = engine.lock_contract(req)
            payload = contract.model_dump()
            payload["remaining_seconds"] = engine.effective_remaining_seconds(contract)
            return {"ok": True, "contract": payload}
        except ContractLockedError as exc:
            raise HTTPException(status_code=403, detail={"code": "CONTRACT_LOCKED", "message": str(exc)})
        except ValueError as exc:
            raise HTTPException(status_code=400, detail={"code": "INVALID_CONTRACT", "message": str(exc)})

    @app.delete("/api/contract")
    @app.post("/api/contract/cancel")
    def cancel_contract_blocked() -> dict[str, Any]:
        raise HTTPException(
            status_code=403,
            detail={
                "code": "ZERO_BYPASS_NO_CANCEL",
                "message": "Contracts cannot be cancelled, paused, or edited once locked.",
            },
        )

    @app.post("/api/contract/abort-dry-run")
    def abort_dry_run() -> dict[str, Any]:
        try:
            aborted = db.abort_dry_run_contract()
            return {"ok": True, "contract": aborted.model_dump()}
        except ContractLockedError as exc:
            raise HTTPException(
                status_code=403,
                detail={"code": "ZERO_BYPASS_NO_CANCEL", "message": str(exc)},
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=404,
                detail={"code": "NO_ACTIVE_CONTRACT", "message": str(exc)},
            )

    @app.get("/api/lab/snapshot")
    def lab_snapshot(simulate_text: str = Query(default="")) -> dict[str, Any]:
        cfg = db.load_config()
        wc = engine.webcam_sensor.capture_lab_frame(include_raw_jpeg=False)
        sim = simulate_text.strip()
        if sim:
            app_name = ""
            window_title = sim
            browser = BrowserTelemetry(
                url=sim if "://" in sim or "." in sim else "",
                title=sim,
                domain=sim.split("/")[0].replace("https://", "").replace("http://", "").replace("www.", "") if "." in sim else "",
            )
            idle_seconds = 0.0
        else:
            app_name, window_title = get_foreground_window()
            browser = engine.get_fresh_browser_telemetry()
            idle_seconds = get_idle_seconds()

        screen_sample = engine.screen_sensor.capture(include_jpeg=False)
        verdict = judge.evaluate(
            config=cfg,
            app_name=app_name,
            window_title=window_title,
            browser=browser,
            idle_seconds=idle_seconds,
            screen=screen_sample,
            webcam=wc,
            tracking_mode="screen_and_webcam",
            allow_vision=False,
        )
        frame_b64 = base64.b64encode(wc.annotated_jpeg).decode("ascii") if wc.annotated_jpeg else ""
        return {
            "ok": True,
            "annotated_frame_b64": frame_b64,
            "webcam_available": wc.available,
            "webcam_error": wc.error,
            "face_count": wc.face_count,
            "eye_count": wc.eye_count,
            "extension_connected": engine.is_extension_connected(),
            "vision_configured": bool(cfg.vision.enabled and cfg.vision.provider != "none" and cfg.vision.api_key.strip()),
            "eval": verdict.model_dump(),
        }

    @app.post("/api/lab/release")
    def lab_release() -> dict[str, Any]:
        engine.webcam_sensor.release_lab()
        return {"ok": True}

    @app.post("/api/lab/vision-llm-check")
    def lab_vision_llm_check() -> dict[str, Any]:
        cfg = db.load_config()
        if not (cfg.vision.enabled and cfg.vision.provider != "none" and cfg.vision.api_key.strip()):
            raise HTTPException(
                status_code=400,
                detail={"code": "VISION_NOT_CONFIGURED", "message": "Set a Gemini or OpenAI API key in CONFIG → MODEL first."},
            )
        wc = engine.webcam_sensor.capture_lab_frame(include_raw_jpeg=True)
        sc = engine.screen_sensor.capture(include_jpeg=True)
        res = judge._call_vision_llm(cfg.vision, sc.jpeg_bytes, wc.jpeg_bytes, "screen_and_webcam")
        return {
            "ok": True,
            "called": res.called,
            "label": res.label,
            "studying": res.studying,
            "desk_studying": res.desk_studying,
            "on_phone": res.on_phone,
            "confidence": res.confidence,
            "reason": res.reason,
        }

    @app.post("/api/browser-telemetry")
    def browser_telemetry(payload: BrowserTelemetry) -> dict[str, Any]:
        engine.ingest_browser_telemetry(payload)
        active = db.get_active_contract()
        return {
            "ok": True,
            "locked": active is not None,
            "status": active.status if active else "IDLE",
            "is_studying": engine.latest_eval.is_studying if engine.latest_eval else False,
            "credit_mode": engine.latest_eval.credit_mode if engine.latest_eval else "NONE",
            "verified_seconds": active.verified_study_seconds if active else 0.0,
            "target_seconds": active.target_seconds if active else 0.0,
            "remaining_seconds": max(0.0, engine.effective_remaining_seconds(active)) if active else 0.0,
        }

    @app.post("/api/ml/feedback")
    def ml_feedback(req: FeedbackRequest) -> dict[str, Any]:
        try:
            db.add_feedback(req.text, req.is_studying)
            stats = judge.retrain(db.list_feedback())
            return {"ok": True, **stats}
        except ContractLockedError as exc:
            raise HTTPException(status_code=403, detail={"code": "CONTRACT_LOCKED", "message": str(exc)})

    @app.post("/api/ml/predict")
    def ml_predict(req: PredictRequest) -> dict[str, Any]:
        cfg = db.load_config()
        browser = BrowserTelemetry(
            url=req.tab_url,
            title=req.tab_title,
            domain=req.tab_domain,
        )
        verdict = judge.evaluate(
            config=cfg,
            app_name=req.app_name,
            window_title=req.window_title,
            browser=browser if (req.tab_url or req.tab_title or req.tab_domain) else None,
            idle_seconds=0.0,
            screen=ScreenSample(available=False),
            webcam=None,
            tracking_mode="screen_only",
            allow_vision=False,
        )
        return verdict.model_dump()

    @app.post("/api/dispatch/test")
    def test_dispatch(req: DispatchTestRequest) -> dict[str, Any]:
        try:
            db.require_unlocked()
        except ContractLockedError as exc:
            raise HTTPException(status_code=403, detail={"code": "CONTRACT_LOCKED", "message": str(exc)})

        cfg = db.load_config()
        msg = render_failure_message(
            cfg.message_template,
            subject=req.subject,
            target_hours=req.target_hours,
            logged_hours=req.logged_hours,
            deadline_str="23:00 UTC",
            top_distraction=req.top_distraction,
        )
        results = dispatch_message(
            config=cfg,
            recipients=cfg.recipients,
            message=msg,
            dry_run=req.dry_run,
        )
        return {
            "ok": True,
            "dry_run": req.dry_run,
            "message": msg,
            "results": [r.model_dump() for r in results],
        }

    @app.get("/api/history")
    def get_history() -> dict[str, Any]:
        contracts = db.list_contracts(limit=50)
        return {"contracts": [c.model_dump() for c in contracts]}

    return app
