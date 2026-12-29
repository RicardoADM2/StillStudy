from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field

WhatsAppDriver = Literal["meta_cloud", "whatsapp_bridge", "whatsapp_web"]
BridgeProvider = Literal["whapi", "green_api", "evolution", "custom"]
TrackingMode = Literal["screen_and_webcam", "screen_only"]
VisionProvider = Literal["none", "gemini", "openai"]
ContractStatus = Literal["ACTIVE", "PASSED", "FAILED", "CANCELLED"]
RecipientKind = Literal["group", "contact"]
CreditMode = Literal["SCREEN", "WEBCAM_DESK", "NONE"]

DEFAULT_MESSAGE_TEMPLATE = (
    "STUDY CONTRACT FAILED. I committed to {target_hours}h of {subject} "
    "before {deadline_str} and only verified {logged_hours}h "
    "(short by {deficit_minutes}m). Top distraction: {top_distraction}. "
    "— automated StillStudy penalty."
)

DEFAULT_STUDY_DOMAINS = [
    "arxiv.org",
    "scholar.google.com",
    "overleaf.com",
    "mit.edu",
    "ocw.mit.edu",
    "khanacademy.org",
    "brilliant.org",
    "stackexchange.com",
    "stackoverflow.com",
    "wikipedia.org",
    "docs.python.org",
    "cppreference.com",
    "mathworks.com",
    "desmos.com",
    "wolframalpha.com",
    "symbolab.com",
    "github.com",
    "coursera.org",
    "edx.org",
    "canvas",
    "moodle",
    "blackboard",
    "campusvirtual",
    "notion.so",
    "quizlet.com",
    "ankisrs.net",
    "pdf",
]

DEFAULT_DISTRACTION_DOMAINS = [
    "instagram.com",
    "tiktok.com",
    "twitter.com",
    "x.com",
    "reddit.com",
    "netflix.com",
    "twitch.tv",
    "disneyplus.com",
    "primevideo.com",
    "hulu.com",
    "max.com",
    "facebook.com",
    "snapchat.com",
    "pinterest.com",
    "9gag.com",
    "4chan.org",
    "store.steampowered.com",
    "epicgames.com",
    "kick.com",
    "youtube.com/shorts",
    "web.whatsapp.com",
    "amazon.",
    "ebay.",
    "aliexpress.",
    "espn.com",
    "chess.com",
    "lichess.org",
]

DEFAULT_STUDY_APPS = [
    "code.exe",
    "cursor.exe",
    "pycharm64.exe",
    "clion64.exe",
    "matlab.exe",
    "texstudio.exe",
    "texmaker.exe",
    "miktex",
    "obsidian.exe",
    "notion.exe",
    "anki.exe",
    "onenote.exe",
    "acrobat.exe",
    "acrord32.exe",
    "sumatrapdf.exe",
    "foxitpdfreader.exe",
    "zotero.exe",
    "mathematica.exe",
    "octave-gui.exe",
    "windowsterminal.exe",
    "powershell.exe",
    "wt.exe",
    "winword.exe",
    "powerpnt.exe",
    "excel.exe",
]


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def utc_now_iso() -> str:
    return utc_now().isoformat()


class Recipient(BaseModel):
    id: str = Field(default_factory=lambda: uuid4().hex[:10])
    name: str
    target: str  # E.164 phone digits, group JID (...@g.us), or exact WhatsApp Web name
    kind: RecipientKind = "group"
    enabled: bool = True


class WhatsAppConfig(BaseModel):
    driver: WhatsAppDriver = "whatsapp_bridge"
    meta_phone_number_id: str = ""
    meta_access_token: str = ""
    bridge_provider: BridgeProvider = "whapi"
    bridge_url: str = ""
    bridge_token: str = ""
    whatsapp_web_profile_dir: str = "data/wa_profile"
    discord_webhook_url: str = ""
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""


class VisionConfig(BaseModel):
    enabled: bool = False
    provider: VisionProvider = "none"
    api_key: str = ""
    model: str = "gemini-2.5-flash"
    interval_seconds: int = Field(default=120, ge=20, le=900)


class CloudSwitchConfig(BaseModel):
    enabled: bool = False
    worker_url: str = ""
    shared_secret: str = ""


class AppConfig(BaseModel):
    dob_iso: str = "2005-01-01"
    tracking_mode: TrackingMode = "screen_and_webcam"
    idle_threshold_seconds: int = Field(default=90, ge=15, le=600)
    webcam_check_interval_seconds: int = Field(default=15, ge=5, le=120)
    poll_interval_seconds: int = Field(default=5, ge=2, le=30)
    study_domains_allowlist: list[str] = Field(default_factory=lambda: list(DEFAULT_STUDY_DOMAINS))
    distraction_domains_blocklist: list[str] = Field(default_factory=lambda: list(DEFAULT_DISTRACTION_DOMAINS))
    study_apps: list[str] = Field(default_factory=lambda: list(DEFAULT_STUDY_APPS))
    message_template: str = DEFAULT_MESSAGE_TEMPLATE
    recipients: list[Recipient] = Field(default_factory=list)
    whatsapp: WhatsAppConfig = Field(default_factory=WhatsAppConfig)
    vision: VisionConfig = Field(default_factory=VisionConfig)
    cloud_switch: CloudSwitchConfig = Field(default_factory=CloudSwitchConfig)

    def masked_dict(self) -> dict[str, Any]:
        """Return config dictionary with secrets redacted for UI display."""
        data = self.model_dump()

        def _mask(val: str) -> str:
            if not val:
                return ""
            if len(val) <= 6:
                return "******"
            return f"{val[:3]}...{val[-3:]}"

        data["whatsapp"]["meta_access_token"] = _mask(self.whatsapp.meta_access_token)
        data["whatsapp"]["bridge_token"] = _mask(self.whatsapp.bridge_token)
        data["whatsapp"]["discord_webhook_url"] = _mask(self.whatsapp.discord_webhook_url)
        data["whatsapp"]["telegram_bot_token"] = _mask(self.whatsapp.telegram_bot_token)
        data["vision"]["api_key"] = _mask(self.vision.api_key)
        data["cloud_switch"]["shared_secret"] = _mask(self.cloud_switch.shared_secret)
        data["secrets_present"] = {
            "meta_access_token": bool(self.whatsapp.meta_access_token),
            "bridge_token": bool(self.whatsapp.bridge_token),
            "discord_webhook_url": bool(self.whatsapp.discord_webhook_url),
            "telegram_bot_token": bool(self.whatsapp.telegram_bot_token),
            "vision_api_key": bool(self.vision.api_key),
            "cloud_shared_secret": bool(self.cloud_switch.shared_secret),
        }
        return data


class BrowserTelemetry(BaseModel):
    url: str = ""
    title: str = ""
    domain: str = ""
    audible: bool = False
    focused: bool = True
    last_interaction_ms: int = 0
    received_at_epoch: float = 0.0


class EvaluationSample(BaseModel):
    timestamp: str = Field(default_factory=utc_now_iso)
    app_name: str = ""
    window_title: str = ""
    tab_url: str = ""
    tab_title: str = ""
    tab_domain: str = ""
    idle_seconds: float = 0.0
    screen_delta: float = 0.0
    edge_density: float = 0.0
    webcam_available: bool = False
    webcam_checked: bool = False
    face_detected: bool = False
    desk_motion: float = 0.0
    webcam_brightness: float = 0.0
    eye_count: int = 0
    vision_present_prob: float = 0.0
    vision_desk_prob: float = 0.0
    ml_probability: float = 0.0
    combined_probability: float = 0.0
    vision_verdict: str = "OFF"
    is_studying: bool = False
    credit_mode: CreditMode = "NONE"
    reason: str = ""
    distraction_source: str = ""


class DispatchResult(BaseModel):
    channel: str
    recipient_name: str
    target: str
    kind: str
    success: bool
    dry_run: bool = False
    status_code: int | None = None
    detail: str = ""
    sent_at: str = Field(default_factory=utc_now_iso)


class ContractRecord(BaseModel):
    id: str = Field(default_factory=lambda: uuid4().hex[:12].upper())
    subject: str = "Study"
    target_seconds: float
    started_at_utc: str
    deadline_at_utc: str
    monotonic_start: float
    monotonic_deadline_offset: float
    verified_study_seconds: float = 0.0
    desk_study_seconds: float = 0.0
    distracted_seconds: float = 0.0
    tracking_mode: TrackingMode = "screen_and_webcam"
    status: ContractStatus = "ACTIVE"
    recipients_snapshot: list[Recipient] = Field(default_factory=list)
    message_template_snapshot: str = DEFAULT_MESSAGE_TEMPLATE
    distraction_ledger: dict[str, float] = Field(default_factory=dict)
    dispatch_results: list[dict[str, Any]] = Field(default_factory=list)
    cloud_registered: bool = False
    cloud_error: str = ""
    completed_at_utc: str | None = None
    dry_run_only: bool = False
    integrity_hmac: str = ""

    def top_distraction(self) -> str:
        if not self.distraction_ledger:
            return "none recorded"
        name, secs = max(self.distraction_ledger.items(), key=lambda kv: kv[1])
        mins = round(secs / 60.0, 1)
        return f"{name} ({mins}m)"


class LockContractRequest(BaseModel):
    subject: str = Field(default="Physics / Math", min_length=1, max_length=120)
    target_hours: float = Field(gt=0.0, le=24.0)
    window_hours: float = Field(gt=0.0, le=168.0)
    tracking_mode: TrackingMode | None = None
    dry_run_only: bool = False


class FeedbackRequest(BaseModel):
    text: str = Field(min_length=2, max_length=500)
    is_studying: bool


class PredictRequest(BaseModel):
    app_name: str = ""
    window_title: str = ""
    tab_url: str = ""
    tab_title: str = ""
    tab_domain: str = ""


class DispatchTestRequest(BaseModel):
    dry_run: bool = True
    subject: str = "Physics / Test"
    target_hours: float = 4.0
    logged_hours: float = 1.2
    top_distraction: str = "youtube.com (48.0m)"
