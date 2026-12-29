// Passively reports activity timestamp only — NEVER reads or logs keystroke characters.
let lastSent = 0;

function pingActivity() {
  const now = Date.now();
  if (now - lastSent < 2000) return;
  lastSent = now;
  try {
    chrome.runtime.sendMessage({ type: "STILLSTUDY_ACTIVITY", ts: now });
  } catch {
    // Ignore when extension context reloads
  }
}

window.addEventListener("mousemove", pingActivity, { passive: true });
window.addEventListener("keydown", pingActivity, { passive: true });
window.addEventListener("scroll", pingActivity, { passive: true });
window.addEventListener("click", pingActivity, { passive: true });
