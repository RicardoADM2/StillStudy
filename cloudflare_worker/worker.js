/**
 * StillStudy Remote Dead-Man's Switch — Cloudflare Worker
 *
 * Fires automatically on a 1-minute Cron Trigger even if your Windows PC
 * is powered off, disconnected from Wi-Fi, or the local tracker is killed.
 *
 * Zero cancel / zero edit / zero delete endpoints exist.
 *
 * Secrets (set via `wrangler secret put` or Cloudflare Dashboard -> Variables & Secrets):
 *   STILLSTUDY_SECRET     - shared secret sent in X-StillStudy-Secret header
 *   WA_DRIVER             - "whatsapp_bridge" | "meta_cloud"
 *   WA_BRIDGE_PROVIDER    - "whapi" | "green_api" | "evolution" | "custom"
 *   WA_BRIDGE_URL         - e.g. https://gate.whapi.cloud/messages/text
 *   WA_BRIDGE_TOKEN       - Bearer token / apikey
 *   META_PHONE_NUMBER_ID  - Meta Cloud API phone number ID (contacts only, no groups)
 *   META_ACCESS_TOKEN     - Meta Cloud API bearer token
 *   DISCORD_WEBHOOK_URL   - optional backup
 *   TELEGRAM_BOT_TOKEN    - optional backup
 *   TELEGRAM_CHAT_ID      - optional backup
 */

const CONTRACT_KEY = "active_contract";
const LAST_RESULT_KEY = "last_result";

function jsonResp(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderMessage(contract) {
  const targetH = Number((contract.target_seconds / 3600).toFixed(2));
  const loggedH = Number((contract.verified_study_seconds / 3600).toFixed(2));
  const deficitM = Math.max(0, Math.round((targetH - loggedH) * 60));
  const deadlineStr = new Date(contract.deadline_at_ms).toISOString().slice(0, 16).replace("T", " ") + " UTC";
  const tpl = contract.message_template ||
    "STUDY CONTRACT FAILED. I committed to {target_hours}h of {subject} before {deadline_str} and only verified {logged_hours}h (short by {deficit_minutes}m). Top distraction: {top_distraction}. — automated StillStudy penalty.";

  return tpl
    .replaceAll("{subject}", contract.subject || "Study")
    .replaceAll("{target_hours}", String(targetH))
    .replaceAll("{logged_hours}", String(loggedH))
    .replaceAll("{deficit_minutes}", String(deficitM))
    .replaceAll("{top_distraction}", contract.top_distraction || "PC offline / no heartbeat")
    .replaceAll("{deadline_str}", deadlineStr)
    .replaceAll("{timestamp}", new Date().toISOString().slice(0, 16).replace("T", " "));
}

async function dispatchOne(env, recipient, message) {
  const driver = env.WA_DRIVER || "whatsapp_bridge";
  if (driver === "meta_cloud") {
    if (recipient.kind === "group" || String(recipient.target).includes("@g.us")) {
      return { recipient: recipient.name, ok: false, detail: "Meta Cloud API does not support group chats" };
    }
    const digits = String(recipient.target).replace(/\D+/g, "");
    const url = `https://graph.facebook.com/v21.0/${env.META_PHONE_NUMBER_ID}/messages`;
    const r = await fetch(url, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${env.META_ACCESS_TOKEN}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        messaging_product: "whatsapp",
        to: digits,
        type: "text",
        text: { preview_url: false, body: message },
      }),
    });
    return { recipient: recipient.name, ok: r.ok, status: r.status, detail: await r.text() };
  }

  const provider = env.WA_BRIDGE_PROVIDER || "whapi";
  const baseUrl = String(env.WA_BRIDGE_URL || "").replace(/\/+$/, "");
  const token = env.WA_BRIDGE_TOKEN || "";
  const headers = { "Content-Type": "application/json" };
  let url = baseUrl;
  let body;

  if (provider === "whapi") {
    url = baseUrl.endsWith("/messages/text") ? baseUrl : `${baseUrl}/messages/text`;
    if (token) headers.Authorization = `Bearer ${token}`;
    body = { to: recipient.target, body: message };
  } else if (provider === "green_api") {
    const chatId = String(recipient.target).includes("@")
      ? recipient.target
      : `${String(recipient.target).replace(/\D+/g, "")}@c.us`;
    url = baseUrl.includes("sendMessage") ? baseUrl : `${baseUrl}/sendMessage/${token}`;
    body = { chatId, message };
  } else if (provider === "evolution") {
    if (token) headers.apikey = token;
    body = { number: recipient.target, text: message };
  } else {
    if (token) headers.Authorization = `Bearer ${token}`;
    body = { to: recipient.target, name: recipient.name, kind: recipient.kind, message };
  }

  const r = await fetch(url, {
    method: "POST",
    headers,
    body: JSON.stringify(body),
  });
  return { recipient: recipient.name, ok: r.ok, status: r.status, detail: (await r.text()).slice(0, 200) };
}

async function fireFailurePenalty(env, contract) {
  const message = renderMessage(contract);
  const results = [];

  if (contract.dry_run_only) {
    results.push({ ok: true, dry_run: true, message });
  } else {
    for (const r of contract.recipients || []) {
      try {
        results.push(await dispatchOne(env, r, message));
      } catch (err) {
        results.push({ recipient: r.name, ok: false, detail: String(err) });
      }
    }
    if (env.DISCORD_WEBHOOK_URL) {
      try {
        const dr = await fetch(env.DISCORD_WEBHOOK_URL, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ content: message }),
        });
        results.push({ recipient: "discord_backup", ok: dr.ok, status: dr.status });
      } catch (err) {
        results.push({ recipient: "discord_backup", ok: false, detail: String(err) });
      }
    }
    if (env.TELEGRAM_BOT_TOKEN && env.TELEGRAM_CHAT_ID) {
      try {
        const tr = await fetch(`https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/sendMessage`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ chat_id: env.TELEGRAM_CHAT_ID, text: message }),
        });
        results.push({ recipient: "telegram_backup", ok: tr.ok, status: tr.status });
      } catch (err) {
        results.push({ recipient: "telegram_backup", ok: false, detail: String(err) });
      }
    }
  }

  contract.status = "FAILED";
  contract.fired_at_ms = Date.now();
  await env.STILLSTUDY_KV.put(LAST_RESULT_KEY, JSON.stringify({ contract, results }));
  await env.STILLSTUDY_KV.delete(CONTRACT_KEY);
  return results;
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const secret = request.headers.get("X-StillStudy-Secret") || "";
    if (!env.STILLSTUDY_SECRET || secret !== env.STILLSTUDY_SECRET) {
      return jsonResp({ error: "unauthorized" }, 401);
    }

    if (url.pathname === "/contract/status" && request.method === "GET") {
      const active = await env.STILLSTUDY_KV.get(CONTRACT_KEY, "json");
      const last = await env.STILLSTUDY_KV.get(LAST_RESULT_KEY, "json");
      return jsonResp({ active, last });
    }

    if (url.pathname === "/contract/lock" && request.method === "POST") {
      const existing = await env.STILLSTUDY_KV.get(CONTRACT_KEY, "json");
      if (existing && existing.status === "ACTIVE") {
        return jsonResp({ error: "CONTRACT_LOCKED", message: "An active contract already exists." }, 403);
      }
      const body = await request.json();
      const record = {
        contract_id: body.contract_id,
        subject: body.subject || "Study",
        target_seconds: Number(body.target_seconds),
        deadline_at_ms: Number(body.deadline_at_ms),
        verified_study_seconds: 0,
        top_distraction: "PC offline / no heartbeat",
        message_template: body.message_template || "",
        recipients: body.recipients || [],
        dry_run_only: Boolean(body.dry_run_only),
        status: "ACTIVE",
        locked_at_ms: Date.now(),
      };
      await env.STILLSTUDY_KV.put(CONTRACT_KEY, JSON.stringify(record));
      return jsonResp({ ok: true, contract_id: record.contract_id });
    }

    if (url.pathname === "/contract/heartbeat" && request.method === "POST") {
      const active = await env.STILLSTUDY_KV.get(CONTRACT_KEY, "json");
      if (!active) return jsonResp({ ok: false, message: "no active contract" }, 404);
      const body = await request.json();
      if (body.contract_id !== active.contract_id) {
        return jsonResp({ error: "CONTRACT_MISMATCH" }, 403);
      }
      // Monotonic progress only — cannot lower target or extend deadline
      active.verified_study_seconds = Math.max(
        active.verified_study_seconds || 0,
        Number(body.verified_study_seconds || 0)
      );
      if (body.top_distraction) active.top_distraction = String(body.top_distraction);

      if (active.verified_study_seconds >= active.target_seconds || body.status === "PASSED") {
        if (active.verified_study_seconds >= active.target_seconds) {
          active.status = "PASSED";
          active.passed_at_ms = Date.now();
          await env.STILLSTUDY_KV.put(LAST_RESULT_KEY, JSON.stringify({ contract: active, results: [] }));
          await env.STILLSTUDY_KV.delete(CONTRACT_KEY);
          return jsonResp({ ok: true, status: "PASSED" });
        }
      }
      await env.STILLSTUDY_KV.put(CONTRACT_KEY, JSON.stringify(active));
      return jsonResp({ ok: true, status: active.status });
    }

    // Explicitly refuse cancel/delete endpoints
    if (url.pathname.includes("cancel") || request.method === "DELETE") {
      return jsonResp({ error: "ZERO_BYPASS_NO_CANCEL" }, 403);
    }

    return jsonResp({ error: "not_found" }, 404);
  },

  async scheduled(_event, env) {
    const active = await env.STILLSTUDY_KV.get(CONTRACT_KEY, "json");
    if (!active || active.status !== "ACTIVE") return;
    if (Date.now() < active.deadline_at_ms) return;

    if (active.verified_study_seconds >= active.target_seconds) {
      active.status = "PASSED";
      active.passed_at_ms = Date.now();
      await env.STILLSTUDY_KV.put(LAST_RESULT_KEY, JSON.stringify({ contract: active, results: [] }));
      await env.STILLSTUDY_KV.delete(CONTRACT_KEY);
      return;
    }

    await fireFailurePenalty(env, active);
  },
};
