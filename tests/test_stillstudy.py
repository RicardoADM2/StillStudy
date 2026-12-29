from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from stillstudy.database import ContractLockedError, Database
from stillstudy.dispatcher import dispatch_contract_failure, dispatch_message, render_failure_message
from stillstudy.engine import StudyEngine
from stillstudy.ml_judge import StudyMLJudge
from stillstudy.models import (
    AppConfig,
    BrowserTelemetry,
    LockContractRequest,
    Recipient,
    WhatsAppConfig,
)
from stillstudy.sensors import ScreenSample, WebcamSample
from stillstudy.server import create_app


@pytest.fixture()
def tmp_env(tmp_path: Path):
    db = Database(tmp_path / "test.db")
    judge = StudyMLJudge(tmp_path / "model.joblib")
    return db, judge, tmp_path


def test_ml_classifier_accuracy_on_held_out_cases(tmp_env):
    db, judge, _ = tmp_env
    cfg = db.load_config()

    held_out = [
        # (app, window_title, url, tab_title, expected_study)
        ("sumatrapdf.exe", "Electrodynamics Griffiths chapter 7.pdf", "", "", True),
        ("brave.exe", "MIT 8.02 Lecture 12 Maxwell Equations - YouTube", "https://youtube.com/watch?v=abc", "MIT 8.02 Lecture 12 Maxwell Equations derivation", True),
        ("code.exe", "solver.cpp - Visual Studio Code", "", "", True),
        ("brave.exe", "Overleaf Online LaTeX Editor", "https://overleaf.com/project/123", "Informe Practica 8 LaTeX", True),
        ("brave.exe", "arXiv quantum harmonic oscillator", "https://arxiv.org/abs/2401.0001", "Quantum Harmonic Oscillator Paper PDF", True),
        ("anki.exe", "Anki - Physics Formulas", "", "", True),
        ("brave.exe", "3Blue1Brown eigenvalues eigenvectors", "https://youtube.com/watch?v=xyz", "3Blue1Brown Essence of linear algebra eigenvalues", True),
        ("brave.exe", "Instagram Reels", "https://instagram.com/reels/123", "Instagram Reels", False),
        ("brave.exe", "YouTube Shorts", "https://youtube.com/shorts/999", "funny cat prank viral", False),
        ("brave.exe", "Netflix", "https://netflix.com/browse", "Watch Breaking Bad Netflix", False),
        ("brave.exe", "Reddit memes", "https://reddit.com/r/memes", "r/memes top posts", False),
        ("brave.exe", "Twitch", "https://twitch.tv/streamer", "Valorant live stream gaming", False),
        ("steam.exe", "Steam", "", "", False),
        ("discord.exe", "Discord #general", "", "", False),
    ]

    correct = 0
    for app, win, url, tab_t, expected in held_out:
        browser = BrowserTelemetry(url=url, title=tab_t) if url else None
        verdict = judge.evaluate(
            config=cfg,
            app_name=app,
            window_title=win,
            browser=browser,
            idle_seconds=5.0,
            screen=ScreenSample(available=True, screen_delta=2.0),
            webcam=None,
            tracking_mode="screen_only",
            allow_vision=False,
        )
        if verdict.is_studying == expected:
            correct += 1

    accuracy = correct / len(held_out)
    assert accuracy >= 0.90, f"Expected >= 90% accuracy, got {accuracy:.2%}"


def test_screen_and_webcam_fusion_rules(tmp_env):
    db, judge, _ = tmp_env
    cfg = db.load_config()

    # 1. Study screen + active keyboard -> SCREEN
    v1 = judge.evaluate(
        config=cfg,
        app_name="sumatrapdf.exe",
        window_title="Tipler Physics Vol 1.pdf",
        browser=None,
        idle_seconds=10.0,
        screen=ScreenSample(available=True, screen_delta=1.0),
        webcam=WebcamSample(available=True, face_detected=False, desk_motion=0.0, brightness=80.0),
        tracking_mode="screen_and_webcam",
        allow_vision=False,
    )
    assert v1.is_studying is True
    assert v1.credit_mode == "SCREEN"

    # 2. Idle on PDF + webcam detects student at desk -> WEBCAM_DESK (wait: face_detected keeps screen active or desk credit)
    v2 = judge.evaluate(
        config=cfg,
        app_name="explorer.exe",
        window_title="Program Manager",
        browser=None,
        idle_seconds=300.0,
        screen=ScreenSample(available=True, screen_delta=0.0),
        webcam=WebcamSample(available=True, face_detected=True, desk_motion=6.2, brightness=90.0),
        tracking_mode="screen_and_webcam",
        allow_vision=False,
    )
    # explorer blank desktop ml_prob is low (< 0.35), so no free desk credit when on blank explorer if distraction
    # Now check a neutral PDF with high idle and only desk motion (no face looking directly at screen -> notebook study)
    v3 = judge.evaluate(
        config=cfg,
        app_name="sumatrapdf.exe",
        window_title="Hoja 5 Electromagnetismo.pdf",
        browser=None,
        idle_seconds=400.0,
        screen=ScreenSample(available=True, screen_delta=0.0),
        webcam=WebcamSample(available=True, face_detected=False, desk_motion=7.5, brightness=90.0),
        tracking_mode="screen_and_webcam",
        allow_vision=False,
    )
    assert v3.is_studying is True
    assert v3.credit_mode == "WEBCAM_DESK"

    # 3. Distraction tab + webcam face present -> FALSE (no cheating!)
    v4 = judge.evaluate(
        config=cfg,
        app_name="brave.exe",
        window_title="Instagram",
        browser=BrowserTelemetry(url="https://instagram.com/reels", title="Reels"),
        idle_seconds=5.0,
        screen=ScreenSample(available=True, screen_delta=5.0),
        webcam=WebcamSample(available=True, face_detected=True, desk_motion=8.0, brightness=90.0),
        tracking_mode="screen_and_webcam",
        allow_vision=False,
    )
    assert v4.is_studying is False
    assert v4.credit_mode == "NONE"
    assert "instagram.com" in v4.distraction_source

    # 4. Idle PDF + empty webcam -> FALSE
    v5 = judge.evaluate(
        config=cfg,
        app_name="sumatrapdf.exe",
        window_title="Hoja 5 Electromagnetismo.pdf",
        browser=None,
        idle_seconds=400.0,
        screen=ScreenSample(available=True, screen_delta=0.0),
        webcam=WebcamSample(available=True, face_detected=False, desk_motion=0.2, brightness=90.0),
        tracking_mode="screen_and_webcam",
        allow_vision=False,
    )
    assert v5.is_studying is False
    assert v5.credit_mode == "NONE"


def test_zero_bypass_lock_and_api_403s(tmp_path: Path):
    app = create_app(
        db_path=tmp_path / "api.db",
        model_path=tmp_path / "api_model.joblib",
        start_background_loop=False,
    )
    client = TestClient(app)

    # Save valid recipient first while unlocked
    r = client.get("/api/state")
    assert r.status_code == 200
    cfg = r.json()["config"]
    cfg["recipients"] = [
        {"id": "grp1", "name": "Physics Squad", "target": "120363012345678901@g.us", "kind": "group", "enabled": True}
    ]
    save_res = client.put("/api/config", json=cfg)
    assert save_res.status_code == 200

    # Dry-run test works while unlocked
    dt = client.post("/api/dispatch/test", json={"dry_run": True, "subject": "Mechanics", "target_hours": 4.0, "logged_hours": 1.0})
    assert dt.status_code == 200
    assert dt.json()["results"][0]["dry_run"] is True
    assert "Mechanics" in dt.json()["message"]

    # Lock contract
    lk = client.post(
        "/api/contract/lock",
        json={"subject": "Electromagnetism", "target_hours": 2.0, "window_hours": 4.0, "dry_run_only": True},
    )
    assert lk.status_code == 200
    assert lk.json()["contract"]["status"] == "ACTIVE"

    # Every mutation/cancel endpoint must now return 403
    assert client.put("/api/config", json=cfg).status_code == 403
    assert client.delete("/api/contract").status_code == 403
    assert client.post("/api/contract/cancel").status_code == 403
    assert client.post("/api/ml/feedback", json={"text": "instagram reels", "is_studying": True}).status_code == 403
    assert client.post("/api/dispatch/test", json={"dry_run": True}).status_code == 403

    # Browser telemetry still accepted cleanly while locked
    bt = client.post(
        "/api/browser-telemetry",
        json={"url": "https://arxiv.org/abs/1234", "title": "Quantum Paper", "domain": "arxiv.org", "last_interaction_ms": 0},
    )
    assert bt.status_code == 200
    assert bt.json()["locked"] is True


def test_monotonic_clock_tamper_and_failure_dispatch(tmp_env):
    db, judge, _ = tmp_env
    cfg = db.load_config()
    cfg.recipients = [
        Recipient(name="Study Group", target="120363011111111111@g.us", kind="group", enabled=True)
    ]
    db.save_config(cfg)

    base_wall = datetime(2026, 12, 29, 18, 0, 0, tzinfo=timezone.utc)
    fake_clock = {"wall": base_wall, "mono": 1000.0}
    dispatched: list[tuple[str, int]] = []

    def fake_dispatch(_cfg, contract):
        dispatched.append((contract.id, int(contract.verified_study_seconds)))
        return ("FAILED MSG", [{"channel": "whatsapp_bridge:whapi", "recipient_name": "Study Group", "target": "120363011111111111@g.us", "kind": "group", "success": True, "detail": "sent"}])

    engine = StudyEngine(
        db=db,
        judge=judge,
        screen_sensor=MagicMock(capture=lambda include_jpeg=False: ScreenSample(available=True, screen_delta=0.0)),
        webcam_sensor=MagicMock(capture=lambda include_jpeg=False: WebcamSample(available=True, face_detected=False, desk_motion=0.0, brightness=80.0)),
        foreground_fn=lambda: ("brave.exe", "Reddit r/memes"),
        idle_fn=lambda: 5.0,
        wall_time_fn=lambda: fake_clock["wall"],
        monotonic_fn=lambda: fake_clock["mono"],
        dispatcher_fn=fake_dispatch,
        register_cloud_fn=lambda _c, _k: (False, "disabled"),
        heartbeat_cloud_fn=lambda _c, _k: (False, "disabled"),
    )
    engine.ingest_browser_telemetry(BrowserTelemetry(url="https://reddit.com/r/memes", title="memes", domain="reddit.com"))

    contract = engine.lock_contract(
        LockContractRequest(subject="Physics II", target_hours=1.0, window_hours=2.0, dry_run_only=False)
    )
    assert db.verify_contract_hmac(contract) is True

    # Roll wall clock BACK 5 hours to attempt cheating, while monotonic clock moves past 2h window
    fake_clock["wall"] = base_wall - timedelta(hours=5)
    fake_clock["mono"] = 1000.0 + (2.0 * 3600.0) + 10.0

    assert engine.effective_remaining_seconds(contract) <= 0.0
    engine.tick(dt_override=5.0, allow_vision=False)

    done = db.get_contract(contract.id)
    assert done is not None
    assert done.status == "FAILED"
    assert len(dispatched) == 1
    assert len(done.dispatch_results) == 1


def test_passing_contract_does_not_dispatch(tmp_env):
    db, judge, _ = tmp_env
    cfg = db.load_config()
    cfg.recipients = [Recipient(name="Friend", target="34600111222", kind="contact", enabled=True)]
    db.save_config(cfg)

    base_wall = datetime(2026, 12, 29, 18, 0, 0, tzinfo=timezone.utc)
    fake_clock = {"wall": base_wall, "mono": 500.0}
    dispatched = []

    engine = StudyEngine(
        db=db,
        judge=judge,
        screen_sensor=MagicMock(capture=lambda include_jpeg=False: ScreenSample(available=True, screen_delta=2.0)),
        webcam_sensor=MagicMock(capture=lambda include_jpeg=False: WebcamSample(available=True, face_detected=True, desk_motion=2.0, brightness=80.0)),
        foreground_fn=lambda: ("texstudio.exe", "ApuntesFF2.tex - TeXstudio"),
        idle_fn=lambda: 3.0,
        wall_time_fn=lambda: fake_clock["wall"],
        monotonic_fn=lambda: fake_clock["mono"],
        dispatcher_fn=lambda _c, k: (dispatched.append(k.id) or ("", [])),
        register_cloud_fn=lambda _c, _k: (False, "disabled"),
        heartbeat_cloud_fn=lambda _c, _k: (False, "disabled"),
    )

    contract = engine.lock_contract(
        LockContractRequest(subject="LaTeX Notes", target_hours=0.02, window_hours=1.0, dry_run_only=True)
    )
    engine.tick(dt_override=120.0, allow_vision=False)

    done = db.get_contract(contract.id)
    assert done is not None
    assert done.status == "PASSED"
    assert dispatched == []


def test_whatsapp_meta_and_bridge_payloads():
    msg = render_failure_message(
        "FAIL {subject}: {logged_hours}h/{target_hours}h (-{deficit_minutes}m) top={top_distraction}",
        subject="QM",
        target_hours=4.0,
        logged_hours=1.5,
        deadline_str="23:00 UTC",
        top_distraction="youtube.com (30.0m)",
    )
    assert msg == "FAIL QM: 1.5h/4h (-150m) top=youtube.com (30.0m)"

    # Meta Cloud rejects group JID cleanly with clear guidance
    meta_cfg = AppConfig(
        whatsapp=WhatsAppConfig(driver="meta_cloud", meta_phone_number_id="111", meta_access_token="tok")
    )
    grp = Recipient(name="Group", target="1203630123@g.us", kind="group", enabled=True)
    res_grp = dispatch_message(meta_cfg, [grp], msg, dry_run=False)
    assert res_grp[0].success is False
    assert "individual phone numbers" in res_grp[0].detail

    # Meta Cloud sends individual phone number
    contact = Recipient(name="Alex", target="+34 612 345 678", kind="contact", enabled=True)
    mock_resp = MagicMock(status_code=200, text='{"messages":[{"id":"wamid.1"}]}')
    with patch("stillstudy.dispatcher.requests.post", return_value=mock_resp) as m_post:
        res_c = dispatch_message(meta_cfg, [contact], msg, dry_run=False)
        assert res_c[0].success is True
        assert m_post.call_args.kwargs["json"]["to"] == "34612345678"

    # Whapi bridge sends group JID
    bridge_cfg = AppConfig(
        whatsapp=WhatsAppConfig(
            driver="whatsapp_bridge",
            bridge_provider="whapi",
            bridge_url="https://gate.whapi.cloud",
            bridge_token="whapi_tok",
        )
    )
    with patch("stillstudy.dispatcher.requests.post", return_value=mock_resp) as m_post:
        res_b = dispatch_message(bridge_cfg, [grp], msg, dry_run=False)
        assert res_b[0].success is True
        assert m_post.call_args.args[0] == "https://gate.whapi.cloud/messages/text"
        assert m_post.call_args.kwargs["json"]["to"] == "1203630123@g.us"


def test_ml_feedback_retraining(tmp_env):
    db, judge, _ = tmp_env
    # Add feedback forcing a niche domain to be classified as distraction
    db.add_feedback("brave.exe nicheforum.example.org memes gossip thread", False)
    db.add_feedback("brave.exe nicheforum.example.org memes gossip thread", False)
    db.add_feedback("brave.exe nicheforum.example.org memes gossip thread", False)
    stats = judge.retrain(db.list_feedback())
    assert stats["training_samples"] > 100
    p = judge.predict_text_probability("brave.exe nicheforum.example.org memes gossip thread")
    assert p < 0.45


def test_domain_boundary_matching_prevents_x_com_false_positives(tmp_env):
    db, judge, _ = tmp_env
    cfg = db.load_config()

    # latex.com / overleaf-latex.org must NOT be blocked by "x.com"
    v_latex = judge.evaluate(
        config=cfg,
        app_name="brave.exe",
        window_title="LaTeX math reference",
        browser=BrowserTelemetry(url="https://latex.com/docs/equations", title="LaTeX Equations", domain="latex.com"),
        idle_seconds=2.0,
        screen=ScreenSample(available=True, screen_delta=1.0),
        webcam=None,
        tracking_mode="screen_only",
        allow_vision=False,
    )
    assert "x.com" not in v_latex.reason

    # Real x.com / mobile.x.com MUST still be blocked
    v_x = judge.evaluate(
        config=cfg,
        app_name="brave.exe",
        window_title="Home / X",
        browser=BrowserTelemetry(url="https://mobile.x.com/home", title="Home / X", domain="mobile.x.com"),
        idle_seconds=2.0,
        screen=ScreenSample(available=True, screen_delta=1.0),
        webcam=None,
        tracking_mode="screen_only",
        allow_vision=False,
    )
    assert v_x.is_studying is False
    assert "x.com" in v_x.reason

    # netflix.com must match netflix.com, NOT x.com
    v_nf = judge.evaluate(
        config=cfg,
        app_name="brave.exe",
        window_title="Netflix",
        browser=BrowserTelemetry(url="https://netflix.com/watch/1", title="Watch", domain="netflix.com"),
        idle_seconds=2.0,
        screen=ScreenSample(available=True, screen_delta=1.0),
        webcam=None,
        tracking_mode="screen_only",
        allow_vision=False,
    )
    assert v_nf.is_studying is False
    assert v_nf.distraction_source == "netflix.com"
    assert v_nf.reason == "blocked distraction (netflix.com)"


def test_abort_dry_run_and_lab_snapshot(tmp_path: Path):
    app = create_app(
        db_path=tmp_path / "lab.db",
        model_path=tmp_path / "lab_model.joblib",
        start_background_loop=False,
    )
    client = TestClient(app)

    # 1. Dry-run contract CAN be aborted cleanly via /api/contract/abort-dry-run
    lk_dry = client.post(
        "/api/contract/lock",
        json={"subject": "Test Dry", "target_hours": 1.0, "window_hours": 2.0, "dry_run_only": True},
    )
    assert lk_dry.status_code == 200
    assert client.post("/api/contract/abort-dry-run").status_code == 200
    assert client.get("/api/state").json()["locked"] is False

    # 2. Real contract CANNOT be aborted (403 ZERO_BYPASS_NO_CANCEL)
    cfg = client.get("/api/state").json()["config"]
    cfg["recipients"] = [{"id": "r1", "name": "Group", "target": "12036301@g.us", "kind": "group", "enabled": True}]
    assert client.put("/api/config", json=cfg).status_code == 200
    lk_real = client.post(
        "/api/contract/lock",
        json={"subject": "Real Exam", "target_hours": 1.0, "window_hours": 2.0, "dry_run_only": False},
    )
    assert lk_real.status_code == 200
    assert client.post("/api/contract/abort-dry-run").status_code == 403
    assert client.get("/api/state").json()["locked"] is True

    # 3. Lab snapshot endpoint returns continuous probabilities
    with patch.object(
        app.state.engine.webcam_sensor,
        "capture_lab_frame",
        return_value=WebcamSample(
            available=True,
            face_detected=True,
            face_count=1,
            eye_count=2,
            desk_motion=6.0,
            brightness=90.0,
            present_prob=0.91,
            desk_prob=0.87,
            annotated_jpeg=b"fakejpg",
        ),
    ):
        snap = client.get("/api/lab/snapshot?simulate_text=MIT+8.02+Maxwell+lecture")
        assert snap.status_code == 200
        body = snap.json()
        assert body["face_count"] == 1
        assert body["eye_count"] == 2
        ev = body["eval"]
        assert 0.0 <= ev["combined_probability"] <= 1.0
        assert ev["vision_desk_prob"] == 0.87
        assert ev["is_studying"] is True
        assert client.post("/api/lab/release").status_code == 200
