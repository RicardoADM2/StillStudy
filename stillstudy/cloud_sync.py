from __future__ import annotations

from datetime import datetime
from typing import Any

import requests

from .models import CloudSwitchConfig, ContractRecord


def _headers(cfg: CloudSwitchConfig) -> dict[str, str]:
    return {
        "Content-Type": "application/json",
        "X-StillStudy-Secret": cfg.shared_secret.strip(),
    }


def register_cloud_contract(cfg: CloudSwitchConfig, contract: ContractRecord) -> tuple[bool, str]:
    if not cfg.enabled or not cfg.worker_url.strip():
        return (False, "cloud switch disabled")
    url = cfg.worker_url.strip().rstrip("/") + "/contract/lock"
    deadline_ms = int(datetime.fromisoformat(contract.deadline_at_utc).timestamp() * 1000)
    payload: dict[str, Any] = {
        "contract_id": contract.id,
        "subject": contract.subject,
        "target_seconds": contract.target_seconds,
        "deadline_at_ms": deadline_ms,
        "message_template": contract.message_template_snapshot,
        "recipients": [r.model_dump() for r in contract.recipients_snapshot if r.enabled],
        "dry_run_only": contract.dry_run_only,
    }
    try:
        resp = requests.post(url, headers=_headers(cfg), json=payload, timeout=15)
        if 200 <= resp.status_code < 300:
            return (True, "armed on Cloudflare edge")
        return (False, f"HTTP {resp.status_code}: {resp.text[:200]}")
    except Exception as exc:
        return (False, str(exc)[:200])


def push_cloud_heartbeat(cfg: CloudSwitchConfig, contract: ContractRecord) -> tuple[bool, str]:
    if not cfg.enabled or not cfg.worker_url.strip():
        return (False, "cloud switch disabled")
    url = cfg.worker_url.strip().rstrip("/") + "/contract/heartbeat"
    payload = {
        "contract_id": contract.id,
        "verified_study_seconds": contract.verified_study_seconds,
        "top_distraction": contract.top_distraction(),
        "status": contract.status,
    }
    try:
        resp = requests.post(url, headers=_headers(cfg), json=payload, timeout=10)
        if 200 <= resp.status_code < 300:
            return (True, "ok")
        return (False, f"HTTP {resp.status_code}: {resp.text[:160]}")
    except Exception as exc:
        return (False, str(exc)[:160])
