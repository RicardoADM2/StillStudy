const ENDPOINT = "http://127.0.0.1:8765/api/browser-telemetry";
let lastInteractionMs = Date.now();
let lastStatus = null;

chrome.runtime.onMessage.addListener((msg) => {
  if (msg && msg.type === "STILLSTUDY_ACTIVITY" && msg.ts) {
    lastInteractionMs = Math.max(lastInteractionMs, Number(msg.ts));
  }
});

function extractDomain(url) {
  try {
    const u = new URL(url);
    let host = u.hostname.toLowerCase().replace(/^www\./, "");
    if (host === "youtube.com" && u.pathname.toLowerCase().startsWith("/shorts")) {
      return "youtube.com/shorts";
    }
    return host;
  } catch {
    return "";
  }
}

async function sendTelemetry() {
  try {
    const win = await chrome.windows.getLastFocused({ populate: false });
    const tabs = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
    const tab = tabs && tabs[0];
    if (!tab || !tab.url) return;

    const payload = {
      url: tab.url,
      title: tab.title || "",
      domain: extractDomain(tab.url),
      audible: Boolean(tab.audible),
      focused: Boolean(win && win.focused),
      last_interaction_ms: lastInteractionMs,
    };

    const resp = await fetch(ENDPOINT, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (resp.ok) {
      lastStatus = await resp.json();
      await chrome.storage.local.set({ stillstudy_status: lastStatus, stillstudy_ok: true });
    } else {
      await chrome.storage.local.set({ stillstudy_ok: false });
    }
  } catch {
    await chrome.storage.local.set({ stillstudy_ok: false });
  }
}

chrome.tabs.onActivated.addListener(sendTelemetry);
chrome.tabs.onUpdated.addListener((_id, changeInfo) => {
  if (changeInfo.status === "complete" || changeInfo.title || changeInfo.url) {
    sendTelemetry();
  }
});

setInterval(sendTelemetry, 3000);
chrome.alarms.create("stillstudy-ping", { periodInMinutes: 0.5 });
chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === "stillstudy-ping") sendTelemetry();
});
sendTelemetry();
