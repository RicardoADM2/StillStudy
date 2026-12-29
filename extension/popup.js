function fmt(sec) {
  const s = Math.max(0, Math.floor(sec || 0));
  const h = String(Math.floor(s / 3600)).padStart(2, "0");
  const m = String(Math.floor((s % 3600) / 60)).padStart(2, "0");
  const r = String(s % 60).padStart(2, "0");
  return `${h}:${m}:${r}`;
}

async function render() {
  const el = document.getElementById("body");
  try {
    const res = await fetch("http://127.0.0.1:8765/api/state");
    const d = await res.json();
    if (!d.locked) {
      el.className = "row";
      const ev = d.latest_eval;
      el.textContent = `STATE: UNLOCKED\nML: ${ev ? (ev.is_studying ? "STUDY" : "OFF") : "IDLE"}`;
      el.style.whiteSpace = "pre-line";
      return;
    }
    const c = d.active_contract;
    const ev = d.latest_eval;
    el.className = "row";
    el.style.whiteSpace = "pre-line";
    el.textContent =
      `STATE: LOCKED\n` +
      `CLOCK: ${ev && ev.is_studying ? ev.credit_mode : "STOPPED"}\n` +
      `VERIFIED: ${fmt(c.verified_study_seconds)} / ${fmt(c.target_seconds)}\n` +
      `DEADLINE: ${fmt(c.remaining_seconds)}`;
  } catch {
    el.className = "row dim";
    el.textContent = "SERVER OFFLINE (127.0.0.1:8765)";
  }
}

render();
