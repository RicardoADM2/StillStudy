const state = {
  data: null,
  configDirty: false,
  trackingMode: "screen_and_webcam",
  recipients: [],
  dismissedContractId: localStorage.getItem("stillstudy_dismissed_id") || "",
  holdTimer: null,
  holdStart: 0,
  dobIso: "2005-01-01",
  labOpen: false,
  labLoopActive: false,
  labTimer: null,
};

const HOLD_MS = 3500;
const $ = (id) => document.getElementById(id);

function showToast(msg) {
  const el = $("toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(showToast._t);
  showToast._t = setTimeout(() => el.classList.add("hidden"), 2400);
}

function fmtHMS(totalSec) {
  const s = Math.max(0, Math.floor(totalSec || 0));
  const hh = String(Math.floor(s / 3600)).padStart(2, "0");
  const mm = String(Math.floor((s % 3600) / 60)).padStart(2, "0");
  const ss = String(s % 60).padStart(2, "0");
  return `${hh}:${mm}:${ss}`;
}

function escAttr(str) {
  return String(str || "")
    .replaceAll("&", "&amp;")
    .replaceAll('"', "&quot;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;");
}

function updateAgeClock() {
  const dob = new Date(`${state.dobIso || "2005-01-01"}T00:00:00Z`);
  if (!Number.isNaN(dob.getTime())) {
    const years = (Date.now() - dob.getTime()) / (365.2425 * 24 * 3600 * 1000);
    $("age-clock").textContent = years.toFixed(8);
  }
  requestAnimationFrame(updateAgeClock);
}

function openDrawer() {
  if (state.data?.locked) return;
  $("config-drawer").classList.remove("hidden");
  $("drawer-backdrop").classList.remove("hidden");
  $("config-drawer").setAttribute("aria-hidden", "false");
}

function closeDrawer() {
  $("config-drawer").classList.add("hidden");
  $("drawer-backdrop").classList.add("hidden");
  $("config-drawer").setAttribute("aria-hidden", "true");
}

function setProbBar(fillId, valId, prob) {
  const pct = Math.round(Math.max(0, Math.min(1, Number(prob || 0))) * 100);
  $(fillId).style.width = `${pct}%`;
  $(valId).textContent = `${pct}%`;
}

async function pollLabOnce() {
  if (!state.labOpen) return;
  const sim = encodeURIComponent($("lab-sim-input").value.trim());
  try {
    const res = await fetch(`/api/lab/snapshot?simulate_text=${sim}`);
    const data = await res.json();
    if (!state.labOpen) return;

    if (data.annotated_frame_b64) {
      $("lab-cam-img").src = `data:image/jpeg;base64,${data.annotated_frame_b64}`;
      $("lab-cam-status").textContent = data.extension_connected
        ? "CAMERA: LIVE · EXTENSION: LINKED"
        : "CAMERA: LIVE · EXTENSION: OFFLINE";
    } else {
      $("lab-cam-status").textContent = `CAMERA UNAVAILABLE: ${data.webcam_error || "busy"}`;
    }

    const ev = data.eval;
    if (ev) {
      const verdict = $("lab-verdict");
      if (ev.is_studying) {
        verdict.textContent = ev.credit_mode === "WEBCAM_DESK" ? "DESK." : "STUDYING.";
        verdict.classList.remove("stopped");
      } else {
        verdict.textContent = "STOPPED.";
        verdict.classList.add("stopped");
      }
      setProbBar("prob-combined-fill", "prob-combined-val", ev.combined_probability);
      setProbBar("prob-vision-fill", "prob-vision-val", ev.vision_desk_prob);
      setProbBar("prob-ml-fill", "prob-ml-val", ev.ml_probability);
      $("lab-vision-meta").textContent =
        `FACE=${data.face_count || 0} · EYES=${data.eye_count || 0} · MOTION=${Number(ev.desk_motion || 0).toFixed(1)} · BRIGHT=${Number(ev.webcam_brightness || 0).toFixed(0)}`;
      $("lab-ml-meta").textContent = `${ev.reason}`;
    }
  } catch {
    $("lab-cam-status").textContent = "LAB POLL ERROR";
  }

  if (state.labOpen) {
    state.labTimer = setTimeout(pollLabOnce, 350);
  }
}

function openLab() {
  if (state.data?.locked && !state.data?.active_contract?.dry_run_only) return;
  closeDrawer();
  state.labOpen = true;
  $("lab-overlay").classList.remove("hidden");
  $("lab-overlay").setAttribute("aria-hidden", "false");
  clearTimeout(state.labTimer);
  pollLabOnce();
}

function closeLab() {
  if (!state.labOpen) return;
  state.labOpen = false;
  clearTimeout(state.labTimer);
  state.labTimer = null;
  $("lab-overlay").classList.add("hidden");
  $("lab-overlay").setAttribute("aria-hidden", "true");
  fetch("/api/lab/release", { method: "POST" }).catch(() => {});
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
}

function renderRecipients() {
  const list = $("recipients-list");
  list.innerHTML = "";
  if (state.recipients.length === 0) {
    list.innerHTML = `<div class="mono tiny dim">None</div>`;
    return;
  }
  state.recipients.forEach((r, idx) => {
    const row = document.createElement("div");
    row.className = "recipient-row";
    row.innerHTML = `
      <input type="text" data-idx="${idx}" data-field="name" placeholder="Name" value="${escAttr(r.name)}">
      <input type="text" data-idx="${idx}" data-field="target" placeholder="JID / Phone" value="${escAttr(r.target)}">
      <select data-idx="${idx}" data-field="kind">
        <option value="group" ${r.kind === "group" ? "selected" : ""}>GRP</option>
        <option value="contact" ${r.kind === "contact" ? "selected" : ""}>DM</option>
      </select>
      <input type="checkbox" data-idx="${idx}" data-field="enabled" ${r.enabled ? "checked" : ""}>
      <button type="button" class="mini-btn" data-remove="${idx}">×</button>
    `;
    list.appendChild(row);
  });

  list.querySelectorAll("input, select").forEach((el) => {
    el.addEventListener("change", () => {
      const idx = Number(el.dataset.idx);
      const field = el.dataset.field;
      state.recipients[idx][field] = field === "enabled" ? el.checked : el.value;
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
  const res = await fetch("/api/config", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(collectConfigPayload()),
  });
  const data = await res.json();
  if (!res.ok) {
    showToast(data.detail?.message || "ERROR");
    return false;
  }
  state.configDirty = false;
  state.data.config = data.config;
  populateConfigInputs(data.config);
  showToast("SAVED");
  return true;
}

function updateTopAnchor(data) {
  const dot = $("status-dot");
  const txt = $("status-text");
  const cfgBtn = $("btn-open-config");
  const labBtn = $("btn-open-lab");
  const isRealLock = Boolean(data.locked && !data.active_contract?.dry_run_only);

  cfgBtn.classList.toggle("hidden", data.locked);
  labBtn.classList.toggle("hidden", isRealLock);
  if (data.locked) {
    closeDrawer();
    if (isRealLock) closeLab();
    dot.className = "status-dot on";
    txt.textContent = data.active_contract?.dry_run_only ? "DRY LOCK" : "LOCKED";
    return;
  }
  const ev = data.latest_eval;
  const active = Boolean(data.extension_connected || (ev && (ev.face_detected || ev.desk_motion > 4)));
  dot.className = `status-dot${active ? " on" : ""}`;
  txt.textContent = data.extension_connected
    ? "EXT"
    : ev && (ev.face_detected || ev.desk_motion > 4)
    ? "CAM"
    : "LIVE";
}

function renderSensorLine(ev) {
  if (!ev) return;
  const target = ev.tab_domain || ev.app_name || "idle";
  const wc = ev.webcam_available ? `face=${ev.face_detected} motion=${ev.desk_motion}` : "off";
  $("live-sensor-details").textContent =
    `${ev.is_studying ? "STUDY" : "OFF"} (${ev.credit_mode}) · p=${Number(ev.ml_probability).toFixed(2)}\n` +
    `TARGET: ${target} · IDLE: ${Math.round(ev.idle_seconds)}s · CAM: ${wc}`;
}

function renderLockedView(data) {
  const c = data.active_contract;
  const ev = data.latest_eval;
  const verdict = $("locked-verdict");
  if (ev && ev.is_studying) {
    verdict.textContent = ev.credit_mode === "WEBCAM_DESK" ? "DESK." : "STUDYING.";
    verdict.classList.remove("stopped");
  } else {
    verdict.textContent = "STOPPED.";
    verdict.classList.add("stopped");
  }
  $("locked-verified").textContent = fmtHMS(c.verified_study_seconds);
  $("locked-target").textContent = `/ ${fmtHMS(c.target_seconds)}`;
  const pct = Math.min(100, (c.verified_study_seconds / Math.max(1, c.target_seconds)) * 100);
  $("locked-progress-fill").style.width = `${pct.toFixed(1)}%`;
  const armedCount = (c.recipients_snapshot || []).length;
  $("locked-subline").textContent = `${fmtHMS(c.remaining_seconds)} LEFT · ${armedCount} ARMED${c.dry_run_only ? " · DRY" : ""}`;
  $("btn-abort-dry").classList.toggle("hidden", !c.dry_run_only);

  $("locked-top-distraction").textContent = `TOP DISTRACTION: ${c.top_distraction || "none"}`;
  $("locked-audit").innerHTML = (data.audit_log || [])
    .slice(0, 20)
    .map((a) => {
      const cls = a.is_studying ? "studying" : "idle";
      const t = (a.timestamp || "").slice(11, 19);
      const label = a.is_studying ? a.credit_mode : "STOP";
      const src = a.tab_url ? (a.tab_title || a.tab_url) : `${a.app_name || ""} ${a.window_title || ""}`;
      return `<div class="audit-row ${cls}"><span>${t}</span><span>${label}</span><span>${escAttr(src.slice(0, 48))}</span></div>`;
    })
    .join("");
}

function renderTerminalView(c) {
  $("term-title").textContent = c.status === "PASSED" ? "CLEARED." : "FAILED.";
  $("term-summary").textContent = `${fmtHMS(c.verified_study_seconds)} / ${fmtHMS(c.target_seconds)}`;
  $("term-receipts").textContent =
    (c.dispatch_results || []).length === 0
      ? c.status === "PASSED"
        ? "No message sent."
        : "No receipts."
      : c.dispatch_results
          .map((r) => `[${r.success ? "OK" : "FAIL"}] ${r.recipient_name} → ${r.detail}`)
          .join("\n");
}

async function fetchState() {
  try {
    const res = await fetch("/api/state");
    const data = await res.json();
    const firstLoad = state.data === null;
    state.data = data;

    if (firstLoad) populateConfigInputs(data.config);
    $("ml-sample-count").textContent = data.ml_training_samples;
    $("ml-feedback-count").textContent = data.feedback_count;

    updateTopAnchor(data);
    renderSensorLine(data.latest_eval);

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
  } catch {
    $("status-text").textContent = "OFFLINE";
    $("status-dot").className = "status-dot";
  }
}

async function loadHistory() {
  const res = await fetch("/api/history");
  const data = await res.json();
  const box = $("history-list");
  if (!data.contracts || data.contracts.length === 0) {
    box.innerHTML = `<div class="dim">Empty</div>`;
    return;
  }
  box.innerHTML = data.contracts
    .map(
      (c) =>
        `<div class="history-item"><div>${c.status} · ${escAttr(c.subject)}</div><div class="dim">${fmtHMS(c.verified_study_seconds)} / ${fmtHMS(c.target_seconds)}</div></div>`
    )
    .join("");
}

async function triggerLock() {
  $("setup-error").classList.add("hidden");
  const saved = await saveConfig();
  if (!saved) return;

  const res = await fetch("/api/contract/lock", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      subject: $("input-subject").value.trim() || "Study",
      target_hours: parseFloat($("input-target-hours").value || "4"),
      window_hours: parseFloat($("input-window-hours").value || "6"),
      tracking_mode: state.trackingMode,
      dry_run_only: $("input-dry-run-only").checked,
    }),
  });
  const data = await res.json();
  if (!res.ok) {
    $("setup-error").textContent = data.detail?.message || "Lock failed.";
    $("setup-error").classList.remove("hidden");
    return;
  }
  closeDrawer();
  showToast("LOCKED");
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
    label.textContent = "HOLD TO LOCK";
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
      label.textContent = pct >= 100 ? "LOCKING..." : `${rem.toFixed(1)}S`;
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
  $("btn-open-config").addEventListener("click", openDrawer);
  $("btn-close-config").addEventListener("click", closeDrawer);
  $("drawer-backdrop").addEventListener("click", closeDrawer);
  $("btn-open-lab").addEventListener("click", openLab);
  $("btn-close-lab").addEventListener("click", closeLab);
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      closeLab();
      closeDrawer();
    }
  });

  $("btn-abort-dry").addEventListener("click", async () => {
    const res = await fetch("/api/contract/abort-dry-run", { method: "POST" });
    const data = await res.json();
    if (!res.ok) return showToast(data.detail?.message || "BLOCKED");
    closeLab();
    showToast("DRY RUN ABORTED");
    fetchState();
  });

  $("btn-lab-vision-llm").addEventListener("click", async () => {
    const out = $("lab-llm-out");
    out.classList.remove("hidden");
    out.textContent = "CALLING VISION LLM...";
    const res = await fetch("/api/lab/vision-llm-check", { method: "POST" });
    const data = await res.json();
    if (!res.ok) {
      out.textContent = data.detail?.message || "Vision API unavailable.";
      return;
    }
    out.textContent = JSON.stringify(data, null, 2);
  });

  $("btn-toggle-log").addEventListener("click", () => {
    $("locked-log-drawer").classList.toggle("hidden");
  });
  $("btn-toggle-receipts").addEventListener("click", () => {
    $("term-receipts").classList.toggle("hidden");
  });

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
    if (confirm("Send a REAL test message to enabled WhatsApp recipients?")) {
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
    out.textContent = `${data.is_studying ? "STUDY" : "DISTRACTION"} · p=${data.ml_probability}\n${data.reason}`;
  });

  const sendFeedback = async (isStudying) => {
    const txt = $("ml-test-input").value.trim();
    if (!txt) return showToast("ENTER TEXT");
    const res = await fetch("/api/ml/feedback", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: txt, is_studying: isStudying }),
    });
    const data = await res.json();
    if (!res.ok) return showToast(data.detail?.message || "LOCKED");
    $("ml-sample-count").textContent = data.training_samples;
    showToast(`RETRAINED (${data.training_samples})`);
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
