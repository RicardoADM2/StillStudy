const state = {
  data: null,
  configDirty: false,
  trackingMode: "screen_and_webcam",
  recipients: [],
  dismissedContractId: localStorage.getItem("stillstudy_dismissed_id") || "",
  holdTimer: null,
  holdStart: 0,
  dobIso: "2005-01-01",
};

const HOLD_MS = 3500;

const $ = (id) => document.getElementById(id);

function showToast(msg) {
  const el = $("toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(showToast._t);
  showToast._t = setTimeout(() => el.classList.add("hidden"), 2800);
}

function fmtHMS(totalSec) {
  const s = Math.max(0, Math.floor(totalSec || 0));
  const hh = String(Math.floor(s / 3600)).padStart(2, "0");
  const mm = String(Math.floor((s % 3600) / 60)).padStart(2, "0");
  const ss = String(s % 60).padStart(2, "0");
  return `${hh}:${mm}:${ss}`;
}

function updateAgeClock() {
  const dob = new Date(`${state.dobIso || "2005-01-01"}T00:00:00Z`);
  if (!Number.isNaN(dob.getTime())) {
    const years = (Date.now() - dob.getTime()) / (365.2425 * 24 * 3600 * 1000);
    $("age-clock").textContent = years.toFixed(8);
  }
  requestAnimationFrame(updateAgeClock);
}

function renderMessagePreview() {
  const tpl = $("input-message-tpl").value || "";
  const subject = $("input-subject").value || "Physics";
  const targetH = parseFloat($("input-target-hours").value || "4");
  const loggedH = Math.min(targetH * 0.3, 1.2);
  const deficitM = Math.max(0, Math.round((targetH - loggedH) * 60));
  const rendered = tpl
    .replaceAll("{subject}", subject)
    .replaceAll("{target_hours}", String(Number(targetH.toFixed(2))))
    .replaceAll("{logged_hours}", String(Number(loggedH.toFixed(2))))
    .replaceAll("{deficit_minutes}", String(deficitM))
    .replaceAll("{top_distraction}", "youtube.com (48.0m)")
    .replaceAll("{deadline_str}", "23:00 UTC")
    .replaceAll("{timestamp}", new Date().toISOString().slice(0, 16).replace("T", " "));
  $("message-preview").textContent = rendered;
}

function updateDriverBoxes() {
  const driver = $("wa-driver").value;
  $("cfg-bridge").classList.toggle("hidden", driver !== "whatsapp_bridge");
  $("cfg-meta").classList.toggle("hidden", driver !== "meta_cloud");
  $("cfg-web").classList.toggle("hidden", driver !== "whatsapp_web");

  const notes = {
    whatsapp_bridge:
      "RECOMMENDED FOR GROUP CHATS: Works with both WhatsApp group JIDs (1203630...@g.us) and contacts, and can fire remotely from the Cloudflare Worker even if this PC is off.",
    whatsapp_web:
      "FREE LOCAL GROUP SENDING: Uses Playwright + your logged-in web.whatsapp.com session. Enter the exact group chat or contact name. PC must remain on at deadline.",
    meta_cloud:
      "OFFICIAL META API LIMITATION: Meta Cloud API only sends to individual phone numbers (E.164 digits, e.g. 34612345678). It does NOT support personal WhatsApp group chats.",
  };
  $("driver-note").textContent = notes[driver] || "";
}

function renderRecipients() {
  const list = $("recipients-list");
  list.innerHTML = "";
  if (state.recipients.length === 0) {
    list.innerHTML = `<div class="mono tiny dim">No WhatsApp groups or contacts configured yet. Click + ADD.</div>`;
    return;
  }
  state.recipients.forEach((r, idx) => {
    const row = document.createElement("div");
    row.className = "recipient-row";
    row.innerHTML = `
      <input type="text" data-idx="${idx}" data-field="name" placeholder="Label (e.g. Physics Group)" value="${escAttr(r.name)}">
      <input type="text" data-idx="${idx}" data-field="target" placeholder="12036...@g.us / 346..." value="${escAttr(r.target)}">
      <select data-idx="${idx}" data-field="kind">
        <option value="group" ${r.kind === "group" ? "selected" : ""}>GROUP</option>
        <option value="contact" ${r.kind === "contact" ? "selected" : ""}>CONTACT</option>
      </select>
      <input type="checkbox" data-idx="${idx}" data-field="enabled" ${r.enabled ? "checked" : ""} title="Enabled">
      <button type="button" class="mini-btn" data-remove="${idx}">X</button>
    `;
    list.appendChild(row);
  });

  list.querySelectorAll("input, select").forEach((el) => {
    el.addEventListener("change", () => {
      const idx = Number(el.dataset.idx);
      const field = el.dataset.field;
      if (field === "enabled") {
        state.recipients[idx].enabled = el.checked;
      } else {
        state.recipients[idx][field] = el.value;
      }
      state.configDirty = true;
    });
  });
  list.querySelectorAll("[data-remove]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.recipients.splice(Number(btn.dataset.remove), 1);
      state.configDirty = true;
      renderRecipients();
    });
  });
}

function escAttr(str) {
  return String(str || "")
    .replaceAll("&", "&amp;")
    .replaceAll('"', "&quot;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;");
}

function populateConfigInputs(cfg) {
  state.dobIso = cfg.dob_iso || "2005-01-01";
  state.trackingMode = cfg.tracking_mode || "screen_and_webcam";
  $("input-dob").value = state.dobIso;
  $("mode-screen-webcam").classList.toggle("active", state.trackingMode === "screen_and_webcam");
  $("mode-screen-only").classList.toggle("active", state.trackingMode === "screen_only");
  $("input-message-tpl").value = cfg.message_template || "";

  $("wa-driver").value = cfg.whatsapp.driver || "whatsapp_bridge";
  $("wa-bridge-provider").value = cfg.whatsapp.bridge_provider || "whapi";
  $("wa-bridge-url").value = cfg.whatsapp.bridge_url || "";
  $("wa-bridge-token").value = cfg.whatsapp.bridge_token || "";
  $("wa-meta-phone-id").value = cfg.whatsapp.meta_phone_number_id || "";
  $("wa-meta-token").value = cfg.whatsapp.meta_access_token || "";
  $("wa-web-profile").value = cfg.whatsapp.whatsapp_web_profile_dir || "data/wa_profile";
  $("wa-discord").value = cfg.whatsapp.discord_webhook_url || "";
  $("wa-tg-chat").value = cfg.whatsapp.telegram_chat_id || "";
  $("wa-tg-token").value = cfg.whatsapp.telegram_bot_token || "";

  $("vision-provider").value = cfg.vision.provider || "none";
  $("vision-model").value = cfg.vision.model || "gemini-2.5-flash";
  $("vision-key").value = cfg.vision.api_key || "";
  $("vision-interval").value = cfg.vision.interval_seconds || 120;

  $("cloud-enabled").checked = Boolean(cfg.cloud_switch.enabled);
  $("cloud-url").value = cfg.cloud_switch.worker_url || "";
  $("cloud-secret").value = cfg.cloud_switch.shared_secret || "";

  state.recipients = (cfg.recipients || []).map((r) => ({ ...r }));
  renderRecipients();
  updateDriverBoxes();
  renderMessagePreview();
}

function collectConfigPayload() {
  const existing = state.data.config;
  const visionProvider = $("vision-provider").value;
  return {
    dob_iso: $("input-dob").value || "2005-01-01",
    tracking_mode: state.trackingMode,
    idle_threshold_seconds: existing.idle_threshold_seconds || 90,
    webcam_check_interval_seconds: existing.webcam_check_interval_seconds || 15,
    poll_interval_seconds: existing.poll_interval_seconds || 5,
    study_domains_allowlist: existing.study_domains_allowlist,
    distraction_domains_blocklist: existing.distraction_domains_blocklist,
    study_apps: existing.study_apps,
    message_template: $("input-message-tpl").value,
    recipients: state.recipients,
    whatsapp: {
      driver: $("wa-driver").value,
      meta_phone_number_id: $("wa-meta-phone-id").value.trim(),
      meta_access_token: $("wa-meta-token").value.trim(),
      bridge_provider: $("wa-bridge-provider").value,
      bridge_url: $("wa-bridge-url").value.trim(),
      bridge_token: $("wa-bridge-token").value.trim(),
      whatsapp_web_profile_dir: $("wa-web-profile").value.trim() || "data/wa_profile",
      discord_webhook_url: $("wa-discord").value.trim(),
      telegram_bot_token: $("wa-tg-token").value.trim(),
      telegram_chat_id: $("wa-tg-chat").value.trim(),
    },
    vision: {
      enabled: visionProvider !== "none",
      provider: visionProvider,
      api_key: $("vision-key").value.trim(),
      model: $("vision-model").value.trim() || "gemini-2.5-flash",
      interval_seconds: Number($("vision-interval").value || 120),
    },
    cloud_switch: {
      enabled: $("cloud-enabled").checked,
      worker_url: $("cloud-url").value.trim(),
      shared_secret: $("cloud-secret").value.trim(),
    },
  };
}

async function saveConfig() {
  const payload = collectConfigPayload();
  const res = await fetch("/api/config", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await res.json();
  if (!res.ok) {
    showToast(data.detail?.message || "Save failed");
    return false;
  }
  state.configDirty = false;
  state.data.config = data.config;
  populateConfigInputs(data.config);
  showToast("CONFIG SAVED");
  return true;
}

function updateTopBadges(data) {
  const ev = data.latest_eval;
  $("badge-ext").textContent = data.extension_connected ? "EXT: LINKED" : "EXT: OFFLINE";
  $("badge-ext").className = `badge ${data.extension_connected ? "badge-ok" : "badge-dim"}`;

  if (ev) {
    $("badge-screen").textContent = ev.is_studying ? "SCREEN: STUDY" : "SCREEN: OFF";
    $("badge-screen").className = `badge ${ev.is_studying ? "badge-ok" : "badge-dim"}`;
    const wcText = !ev.webcam_available
      ? "WEBCAM: IDLE"
      : ev.face_detected
      ? "WEBCAM: AT DESK"
      : ev.desk_motion > 4
      ? "WEBCAM: MOTION"
      : "WEBCAM: EMPTY";
    $("badge-webcam").textContent = wcText;
    $("badge-webcam").className = `badge ${ev.face_detected || ev.desk_motion > 4 ? "badge-ok" : "badge-dim"}`;
  }

  const cloudOn = data.config?.cloud_switch?.enabled && data.config?.cloud_switch?.worker_url;
  $("badge-cloud").textContent = cloudOn ? "CLOUD: ARMED" : "CLOUD: LOCAL";
  $("badge-cloud").className = `badge ${cloudOn ? "badge-ok" : "badge-dim"}`;

  $("badge-lock").textContent = data.locked ? "LOCKED" : "UNLOCKED";
  $("badge-lock").className = `badge ${data.locked ? "badge-locked" : ""}`;
}

function renderLivePreview(ev) {
  if (!ev) return;
  const pill = $("live-verdict-pill");
  pill.textContent = ev.is_studying ? `STUDYING (${ev.credit_mode})` : "NOT STUDYING";
  pill.className = `mono ${ev.is_studying ? "" : "dim"}`;
  const target = ev.tab_domain || ev.app_name || "idle";
  const wc = ev.webcam_available ? `face=${ev.face_detected} motion=${ev.desk_motion}` : "off/unavailable";
  $("live-sensor-details").textContent =
    `TARGET: ${target} | TITLE: ${(ev.tab_title || ev.window_title || "-").slice(0, 64)}\n` +
    `ML p=${Number(ev.ml_probability).toFixed(2)} | IDLE=${Math.round(ev.idle_seconds)}s | WEBCAM: ${wc} | VISION: ${ev.vision_verdict}\n` +
    `REASON: ${ev.reason}`;
}

function renderLockedView(data) {
  const c = data.active_contract;
  const ev = data.latest_eval;
  $("locked-subject").textContent = `CONTRACT ${c.id} · ${c.subject.toUpperCase()} · ${c.tracking_mode.toUpperCase()}${c.dry_run_only ? " · DRY RUN" : ""}`;

  const verdict = $("locked-verdict");
  if (ev && ev.is_studying) {
    verdict.textContent = ev.credit_mode === "WEBCAM_DESK" ? "DESK STUDY." : "STUDYING.";
    verdict.classList.remove("stopped");
  } else {
    verdict.textContent = "CLOCK STOPPED.";
    verdict.classList.add("stopped");
  }
  $("locked-reason").textContent = ev ? ev.reason : "Monitoring...";
  $("locked-progress").textContent = `${fmtHMS(c.verified_study_seconds)} / ${fmtHMS(c.target_seconds)}`;
  const pct = Math.min(100, (c.verified_study_seconds / Math.max(1, c.target_seconds)) * 100);
  $("locked-progress-fill").style.width = `${pct.toFixed(1)}%`;
  $("locked-countdown").textContent = fmtHMS(c.remaining_seconds);
  const screenOnly = Math.max(0, c.verified_study_seconds - c.desk_study_seconds);
  $("locked-credit-meta").textContent =
    `SCREEN: ${fmtHMS(screenOnly)} · DESK: ${fmtHMS(c.desk_study_seconds)} · DISTRACTED: ${fmtHMS(c.distracted_seconds)} · HMAC: ${c.hmac_valid ? "OK" : "TAMPERED"}`;

  const rec = $("locked-recipients");
  rec.innerHTML =
    (c.recipients_snapshot || [])
      .map((r) => `<div>[${r.kind.toUpperCase()}] ${escAttr(r.name)} → ${escAttr(r.target)}</div>`)
      .join("") || `<div class="dim">DRY-RUN CONTRACT (no external recipient)</div>`;

  const distEntries = Object.entries(c.distraction_ledger || {}).sort((a, b) => b[1] - a[1]);
  $("locked-distractions").innerHTML =
    distEntries
      .slice(0, 8)
      .map(([k, v]) => `<div>${escAttr(k)} — ${fmtHMS(v)}</div>`)
      .join("") || `<div class="dim">None logged yet.</div>`;

  $("locked-audit").innerHTML = (data.audit_log || [])
    .slice(0, 25)
    .map((a) => {
      const cls = a.is_studying ? "studying" : "idle";
      const t = (a.timestamp || "").slice(11, 19);
      const label = a.is_studying ? a.credit_mode : "STOP";
      const src = a.tab_url ? (a.tab_title || a.tab_url) : `${a.app_name || ""} ${a.window_title || ""}`;
      return `<div class="audit-row ${cls}"><span>${t}</span><span>${label}</span><span>${escAttr(src.slice(0, 58))} (p=${Number(a.ml_probability).toFixed(2)})</span></div>`;
    })
    .join("");
}

function renderTerminalView(c) {
  $("term-eyebrow").textContent = `CONTRACT ${c.id} · ${c.subject.toUpperCase()}`;
  $("term-title").textContent = c.status === "PASSED" ? "CONTRACT CLEARED." : "CONTRACT FAILED.";
  const logged = (c.verified_study_seconds / 3600).toFixed(2);
  const target = (c.target_seconds / 3600).toFixed(2);
  $("term-summary").textContent =
    c.status === "PASSED"
      ? `Verified ${logged}h / ${target}h before deadline. Penalty disarmed.`
      : `Verified only ${logged}h / ${target}h before deadline. Automated WhatsApp penalty executed.`;
  $("term-receipts").textContent =
    (c.dispatch_results || []).length === 0
      ? c.status === "PASSED"
        ? "No messages dispatched."
        : "No dispatch receipts recorded."
      : c.dispatch_results
          .map(
            (r) =>
              `[${r.success ? "OK" : "FAIL"}] ${r.channel} → ${r.recipient_name} (${r.target})\n  ${r.detail}`
          )
          .join("\n\n");
}

async function fetchState() {
  try {
    const res = await fetch("/api/state");
    const data = await res.json();
    const firstLoad = state.data === null;
    state.data = data;

    if (firstLoad || (!state.configDirty && !data.locked)) {
      if (firstLoad) populateConfigInputs(data.config);
    }

    $("ml-sample-count").textContent = data.ml_training_samples;
    $("ml-feedback-count").textContent = data.feedback_count;
    updateTopBadges(data);
    renderLivePreview(data.latest_eval);

    const completed = data.latest_completed;
    const showTerminal = !data.locked && completed && completed.id !== state.dismissedContractId;

    $("view-setup").classList.toggle("hidden", data.locked || showTerminal);
    $("view-locked").classList.toggle("hidden", !data.locked);
    $("view-terminal").classList.toggle("hidden", !showTerminal);

    if (data.locked) {
      renderLockedView(data);
    } else if (showTerminal) {
      renderTerminalView(completed);
    }
  } catch (err) {
    $("badge-ext").textContent = "SERVER ERROR";
  }
}

async function loadHistory() {
  const res = await fetch("/api/history");
  const data = await res.json();
  const box = $("history-list");
  if (!data.contracts || data.contracts.length === 0) {
    box.innerHTML = `<div class="dim">No contracts logged yet.</div>`;
    return;
  }
  box.innerHTML = data.contracts
    .map(
      (c) => `
      <div class="history-item">
        <div><strong>${c.status}</strong> · ${escAttr(c.subject)} · ${c.id}</div>
        <div class="dim">VERIFIED ${fmtHMS(c.verified_study_seconds)} / ${fmtHMS(c.target_seconds)} · MODE: ${c.tracking_mode}</div>
        <div class="tiny dim">${(c.started_at_utc || "").slice(0, 19).replace("T", " ")} → ${(c.deadline_at_utc || "").slice(0, 19).replace("T", " ")} UTC</div>
      </div>`
    )
    .join("");
}

async function triggerLock() {
  $("setup-error").classList.add("hidden");
  const saved = await saveConfig();
  if (!saved) return;

  const payload = {
    subject: $("input-subject").value.trim() || "Study",
    target_hours: parseFloat($("input-target-hours").value || "4"),
    window_hours: parseFloat($("input-window-hours").value || "6"),
    tracking_mode: state.trackingMode,
    dry_run_only: $("input-dry-run-only").checked,
  };
  const res = await fetch("/api/contract/lock", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await res.json();
  if (!res.ok) {
    $("setup-error").textContent = data.detail?.message || "Failed to lock contract.";
    $("setup-error").classList.remove("hidden");
    return;
  }
  showToast("CONTRACT ARMED. NO BYPASS.");
  fetchState();
}

function wireHoldToLock() {
  const btn = $("btn-hold-lock");
  const fill = $("hold-fill");
  const label = $("hold-label");

  const cancelHold = () => {
    if (state.holdTimer) {
      cancelAnimationFrame(state.holdTimer);
      state.holdTimer = null;
    }
    fill.style.width = "0%";
    label.textContent = "HOLD 3.5S TO LOCK CONTRACT";
  };

  const startHold = (e) => {
    e.preventDefault();
    if (state.holdTimer) return;
    state.holdStart = performance.now();
    const step = (now) => {
      const elapsed = now - state.holdStart;
      const pct = Math.min(100, (elapsed / HOLD_MS) * 100);
      fill.style.width = `${pct}%`;
      const rem = Math.max(0, (HOLD_MS - elapsed) / 1000);
      label.textContent = pct >= 100 ? "ARMING CONTRACT..." : `HOLDING — ${rem.toFixed(1)}S TO LOCK`;
      if (elapsed >= HOLD_MS) {
        cancelHold();
        triggerLock();
      } else {
        state.holdTimer = requestAnimationFrame(step);
      }
    };
    state.holdTimer = requestAnimationFrame(step);
  };

  btn.addEventListener("pointerdown", startHold);
  btn.addEventListener("pointerup", cancelHold);
  btn.addEventListener("pointerleave", cancelHold);
  btn.addEventListener("pointercancel", cancelHold);
}

function initEvents() {
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".tab-pane").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      $(`tab-${btn.dataset.tab}`).classList.add("active");
      if (btn.dataset.tab === "history") loadHistory();
    });
  });

  $("mode-screen-webcam").addEventListener("click", () => {
    state.trackingMode = "screen_and_webcam";
    state.configDirty = true;
    $("mode-screen-webcam").classList.add("active");
    $("mode-screen-only").classList.remove("active");
  });
  $("mode-screen-only").addEventListener("click", () => {
    state.trackingMode = "screen_only";
    state.configDirty = true;
    $("mode-screen-only").classList.add("active");
    $("mode-screen-webcam").classList.remove("active");
  });

  $("wa-driver").addEventListener("change", () => {
    state.configDirty = true;
    updateDriverBoxes();
  });

  ["input-message-tpl", "input-subject", "input-target-hours"].forEach((id) => {
    $(id).addEventListener("input", () => {
      state.configDirty = true;
      renderMessagePreview();
    });
  });

  $("btn-add-recipient").addEventListener("click", () => {
    state.recipients.push({
      id: Math.random().toString(16).slice(2, 12),
      name: "",
      target: "",
      kind: "group",
      enabled: true,
    });
    state.configDirty = true;
    renderRecipients();
  });

  ["btn-save-config", "btn-save-msg", "btn-save-ml", "btn-save-cloud"].forEach((id) => {
    $(id).addEventListener("click", saveConfig);
  });

  const runDispatchTest = async (dryRun) => {
    const saved = await saveConfig();
    if (!saved) return;
    const res = await fetch("/api/dispatch/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        dry_run: dryRun,
        subject: $("input-subject").value || "Physics",
        target_hours: parseFloat($("input-target-hours").value || "4"),
        logged_hours: 1.2,
      }),
    });
    const data = await res.json();
    const out = $("dispatch-test-out");
    out.classList.remove("hidden");
    out.textContent = JSON.stringify(data, null, 2);
  };

  $("btn-test-dry").addEventListener("click", () => runDispatchTest(true));
  $("btn-test-real").addEventListener("click", () => {
    if (confirm("Send a REAL test penalty message to all enabled WhatsApp recipients right now?")) {
      runDispatchTest(false);
    }
  });

  $("btn-ml-predict").addEventListener("click", async () => {
    const txt = $("ml-test-input").value.trim();
    if (!txt) return;
    const res = await fetch("/api/ml/predict", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ window_title: txt, tab_title: txt, tab_url: txt }),
    });
    const data = await res.json();
    const out = $("ml-predict-out");
    out.classList.remove("hidden");
    out.textContent = `VERDICT: ${data.is_studying ? "STUDYING" : "DISTRACTION"} (p=${data.ml_probability})\nREASON: ${data.reason}`;
  });

  const sendFeedback = async (isStudying) => {
    const txt = $("ml-test-input").value.trim();
    if (!txt) return showToast("Enter text to label first");
    const res = await fetch("/api/ml/feedback", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: txt, is_studying: isStudying }),
    });
    const data = await res.json();
    if (!res.ok) return showToast(data.detail?.message || "Blocked");
    $("ml-sample-count").textContent = data.training_samples;
    showToast(`RETRAINED (${data.training_samples} samples)`);
    fetchState();
  };

  $("btn-fb-study").addEventListener("click", () => sendFeedback(true));
  $("btn-fb-distract").addEventListener("click", () => sendFeedback(false));

  $("btn-dismiss-terminal").addEventListener("click", () => {
    if (state.data?.latest_completed?.id) {
      state.dismissedContractId = state.data.latest_completed.id;
      localStorage.setItem("stillstudy_dismissed_id", state.dismissedContractId);
    }
    fetchState();
  });

  wireHoldToLock();
}

initEvents();
updateAgeClock();
fetchState();
setInterval(fetchState, 2000);
