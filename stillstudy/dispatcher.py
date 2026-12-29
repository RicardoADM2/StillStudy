from __future__ import annotations

import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import requests

from .models import (
    AppConfig,
    ContractRecord,
    DEFAULT_MESSAGE_TEMPLATE,
    DispatchResult,
    Recipient,
    WhatsAppConfig,
    utc_now_iso,
)


def normalize_phone_digits(target: str) -> str:
    return re.sub(r"\D+", "", target or "")


def render_failure_message(
    template: str,
    *,
    subject: str,
    target_hours: float,
    logged_hours: float,
    deadline_str: str,
    top_distraction: str,
) -> str:
    deficit_minutes = max(0, int(round((target_hours - logged_hours) * 60)))
    mapping = {
        "subject": subject,
        "target_hours": f"{target_hours:.2f}".rstrip("0").rstrip("."),
        "logged_hours": f"{logged_hours:.2f}".rstrip("0").rstrip("."),
        "deficit_minutes": str(deficit_minutes),
        "top_distraction": top_distraction or "none",
        "deadline_str": deadline_str,
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }

    class _SafeDict(dict):
        def __missing__(self, key: str) -> str:
            return "{" + key + "}"

    tpl = template.strip() or DEFAULT_MESSAGE_TEMPLATE
    return tpl.format_map(_SafeDict(mapping))


def _send_meta_cloud(cfg: WhatsAppConfig, recipient: Recipient, message: str) -> DispatchResult:
    if recipient.kind == "group" or "@g.us" in recipient.target:
        return DispatchResult(
            channel="whatsapp_meta_cloud",
            recipient_name=recipient.name,
            target=recipient.target,
            kind=recipient.kind,
            success=False,
            detail="Meta Cloud API only supports individual phone numbers, NOT group chats. Switch driver to 'whatsapp_bridge' (Whapi/Green-API) or 'whatsapp_web' for groups.",
        )
    if not cfg.meta_phone_number_id.strip() or not cfg.meta_access_token.strip():
        return DispatchResult(
            channel="whatsapp_meta_cloud",
            recipient_name=recipient.name,
            target=recipient.target,
            kind=recipient.kind,
            success=False,
            detail="Missing Meta Cloud Phone Number ID or Access Token.",
        )
    to_digits = normalize_phone_digits(recipient.target)
    if len(to_digits) < 7:
        return DispatchResult(
            channel="whatsapp_meta_cloud",
            recipient_name=recipient.name,
            target=recipient.target,
            kind=recipient.kind,
            success=False,
            detail="Invalid E.164 phone number (digits only, e.g. 34612345678).",
        )
    url = f"https://graph.facebook.com/v21.0/{cfg.meta_phone_number_id.strip()}/messages"
    payload = {
        "messaging_product": "whatsapp",
        "to": to_digits,
        "type": "text",
        "text": {"preview_url": False, "body": message},
    }
    try:
        resp = requests.post(
            url,
            headers={
                "Authorization": f"Bearer {cfg.meta_access_token.strip()}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=20,
        )
        ok = 200 <= resp.status_code < 300
        return DispatchResult(
            channel="whatsapp_meta_cloud",
            recipient_name=recipient.name,
            target=to_digits,
            kind=recipient.kind,
            success=ok,
            status_code=resp.status_code,
            detail="sent" if ok else resp.text[:240],
        )
    except Exception as exc:
        return DispatchResult(
            channel="whatsapp_meta_cloud",
            recipient_name=recipient.name,
            target=to_digits,
            kind=recipient.kind,
            success=False,
            detail=str(exc)[:240],
        )


def _send_whatsapp_bridge(cfg: WhatsAppConfig, recipient: Recipient, message: str) -> DispatchResult:
    base_url = cfg.bridge_url.strip().rstrip("/")
    token = cfg.bridge_token.strip()
    if not base_url:
        return DispatchResult(
            channel=f"whatsapp_bridge:{cfg.bridge_provider}",
            recipient_name=recipient.name,
            target=recipient.target,
            kind=recipient.kind,
            success=False,
            detail="Missing WhatsApp bridge URL.",
        )

    provider = cfg.bridge_provider
    headers = {"Content-Type": "application/json"}
    target = recipient.target.strip()

    if provider == "whapi":
        url = base_url if base_url.endswith("/messages/text") else f"{base_url}/messages/text"
        if token:
            headers["Authorization"] = f"Bearer {token}"
        payload: dict[str, Any] = {"to": target, "body": message}
    elif provider == "green_api":
        chat_id = target if "@" in target else f"{normalize_phone_digits(target)}@c.us"
        if "sendMessage" in base_url:
            url = base_url
        else:
            url = f"{base_url}/sendMessage/{token}" if token else f"{base_url}/sendMessage"
        payload = {"chatId": chat_id, "message": message}
    elif provider == "evolution":
        url = base_url
        if token:
            headers["apikey"] = token
        payload = {"number": target, "text": message}
    else:
        url = base_url
        if token:
            headers["Authorization"] = f"Bearer {token}"
        payload = {
            "to": target,
            "name": recipient.name,
            "kind": recipient.kind,
            "message": message,
        }

    try:
        resp = requests.post(url, headers=headers, json=payload, timeout=20)
        ok = 200 <= resp.status_code < 300
        return DispatchResult(
            channel=f"whatsapp_bridge:{provider}",
            recipient_name=recipient.name,
            target=target,
            kind=recipient.kind,
            success=ok,
            status_code=resp.status_code,
            detail="sent" if ok else resp.text[:240],
        )
    except Exception as exc:
        return DispatchResult(
            channel=f"whatsapp_bridge:{provider}",
            recipient_name=recipient.name,
            target=target,
            kind=recipient.kind,
            success=False,
            detail=str(exc)[:240],
        )


def _send_whatsapp_web_batch(cfg: WhatsAppConfig, recipients: list[Recipient], message: str) -> list[DispatchResult]:
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        return [
            DispatchResult(
                channel="whatsapp_web",
                recipient_name=r.name,
                target=r.target,
                kind=r.kind,
                success=False,
                detail="Playwright not installed. Run scripts\\install_whatsapp_web.ps1 to enable free local WhatsApp Web group sending.",
            )
            for r in recipients
        ]

    profile_dir = Path(cfg.whatsapp_web_profile_dir)
    profile_dir.mkdir(parents=True, exist_ok=True)
    results: list[DispatchResult] = []
    try:
        with sync_playwright() as p:
            ctx = p.chromium.launch_persistent_context(
                str(profile_dir.resolve()),
                headless=False,
                args=["--disable-blink-features=AutomationControlled"],
            )
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto("https://web.whatsapp.com", wait_until="domcontentloaded", timeout=45000)
            # Wait for chat search box (means user is already logged in)
            search_box = page.locator("div[contenteditable='true'][data-tab='3'], input[title='Search input textbox']").first
            search_box.wait_for(state="visible", timeout=60000)

            for r in recipients:
                try:
                    search_box.click()
                    page.keyboard.press("Control+A")
                    page.keyboard.press("Backspace")
                    page.keyboard.type(r.target or r.name, delay=25)
                    time.sleep(1.5)
                    page.keyboard.press("Enter")
                    time.sleep(1.0)
                    msg_box = page.locator("footer div[contenteditable='true']").first
                    msg_box.wait_for(state="visible", timeout=10000)
                    msg_box.click()
                    for idx, line in enumerate(message.splitlines() or [message]):
                        if idx > 0:
                            page.keyboard.press("Shift+Enter")
                        page.keyboard.type(line, delay=10)
                    page.keyboard.press("Enter")
                    time.sleep(1.0)
                    results.append(
                        DispatchResult(
                            channel="whatsapp_web",
                            recipient_name=r.name,
                            target=r.target,
                            kind=r.kind,
                            success=True,
                            detail="sent via WhatsApp Web",
                        )
                    )
                except Exception as exc:
                    results.append(
                        DispatchResult(
                            channel="whatsapp_web",
                            recipient_name=r.name,
                            target=r.target,
                            kind=r.kind,
                            success=False,
                            detail=str(exc)[:220],
                        )
                    )
            ctx.close()
    except Exception as exc:
        if not results:
            return [
                DispatchResult(
                    channel="whatsapp_web",
                    recipient_name=r.name,
                    target=r.target,
                    kind=r.kind,
                    success=False,
                    detail=f"WhatsApp Web failed: {exc}"[:240],
                )
                for r in recipients
            ]
    return results


def _send_backup_channels(cfg: WhatsAppConfig, message: str) -> list[DispatchResult]:
    extras: list[DispatchResult] = []
    if cfg.discord_webhook_url.strip():
        try:
            resp = requests.post(
                cfg.discord_webhook_url.strip(),
                json={"content": message},
                timeout=15,
            )
            extras.append(
                DispatchResult(
                    channel="discord_backup",
                    recipient_name="Discord Webhook",
                    target="webhook",
                    kind="group",
                    success=200 <= resp.status_code < 300,
                    status_code=resp.status_code,
                    detail="sent" if 200 <= resp.status_code < 300 else resp.text[:200],
                )
            )
        except Exception as exc:
            extras.append(
                DispatchResult(
                    channel="discord_backup",
                    recipient_name="Discord Webhook",
                    target="webhook",
                    kind="group",
                    success=False,
                    detail=str(exc)[:200],
                )
            )
    if cfg.telegram_bot_token.strip() and cfg.telegram_chat_id.strip():
        try:
            url = f"https://api.telegram.org/bot{cfg.telegram_bot_token.strip()}/sendMessage"
            resp = requests.post(
                url,
                json={"chat_id": cfg.telegram_chat_id.strip(), "text": message},
                timeout=15,
            )
            extras.append(
                DispatchResult(
                    channel="telegram_backup",
                    recipient_name="Telegram Backup",
                    target=cfg.telegram_chat_id.strip(),
                    kind="group",
                    success=200 <= resp.status_code < 300,
                    status_code=resp.status_code,
                    detail="sent" if 200 <= resp.status_code < 300 else resp.text[:200],
                )
            )
        except Exception as exc:
            extras.append(
                DispatchResult(
                    channel="telegram_backup",
                    recipient_name="Telegram Backup",
                    target=cfg.telegram_chat_id.strip(),
                    kind="group",
                    success=False,
                    detail=str(exc)[:200],
                )
            )
    return extras


def dispatch_message(
    config: AppConfig,
    recipients: list[Recipient],
    message: str,
    dry_run: bool = False,
) -> list[DispatchResult]:
    active = [r for r in recipients if r.enabled]
    if dry_run:
        results = [
            DispatchResult(
                channel=f"{config.whatsapp.driver}:dry_run",
                recipient_name=r.name,
                target=r.target,
                kind=r.kind,
                success=True,
                dry_run=True,
                detail=f"DRY RUN — would send: {message}",
                sent_at=utc_now_iso(),
            )
            for r in active
        ]
        if config.whatsapp.discord_webhook_url.strip():
            results.append(
                DispatchResult(
                    channel="discord_backup:dry_run",
                    recipient_name="Discord Webhook",
                    target="webhook",
                    kind="group",
                    success=True,
                    dry_run=True,
                    detail=f"DRY RUN — would send: {message}",
                )
            )
        if config.whatsapp.telegram_bot_token.strip() and config.whatsapp.telegram_chat_id.strip():
            results.append(
                DispatchResult(
                    channel="telegram_backup:dry_run",
                    recipient_name="Telegram Backup",
                    target=config.whatsapp.telegram_chat_id.strip(),
                    kind="group",
                    success=True,
                    dry_run=True,
                    detail=f"DRY RUN — would send: {message}",
                )
            )
        return results

    results: list[DispatchResult] = []
    if config.whatsapp.driver == "whatsapp_web":
        results.extend(_send_whatsapp_web_batch(config.whatsapp, active, message))
    else:
        for r in active:
            if config.whatsapp.driver == "meta_cloud":
                results.append(_send_meta_cloud(config.whatsapp, r, message))
            else:
                results.append(_send_whatsapp_bridge(config.whatsapp, r, message))

    results.extend(_send_backup_channels(config.whatsapp, message))
    return results


def dispatch_contract_failure(config: AppConfig, contract: ContractRecord) -> tuple[str, list[DispatchResult]]:
    deadline_str = contract.deadline_at_utc[:16].replace("T", " ") + " UTC"
    message = render_failure_message(
        contract.message_template_snapshot,
        subject=contract.subject,
        target_hours=contract.target_seconds / 3600.0,
        logged_hours=contract.verified_study_seconds / 3600.0,
        deadline_str=deadline_str,
        top_distraction=contract.top_distraction(),
    )
    results = dispatch_message(
        config=config,
        recipients=contract.recipients_snapshot,
        message=message,
        dry_run=contract.dry_run_only,
    )
    return message, results
