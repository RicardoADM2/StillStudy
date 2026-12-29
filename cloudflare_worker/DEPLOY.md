# Cloudflare Worker Dead-Man's Switch (Free Tier)

Deploy this so the WhatsApp failure penalty still fires **even if you power off your laptop, cut Wi-Fi, or kill StillStudy**.

1. **Create a free Cloudflare account** and go to **Workers & Pages → KV → Create Namespace** named `STILLSTUDY_KV`.
2. **Create a Worker** named `stillstudy-deadman-switch`, paste `worker.js`, bind the `STILLSTUDY_KV` namespace under **Settings → Bindings**, and add a Cron Trigger `* * * * *` under **Triggers**.
3. Under **Settings → Variables & Secrets**, add:
   - `STILLSTUDY_SECRET` (random strong secret — paste the same one into StillStudy's **CLOUD SWITCH** tab)
   - `WA_DRIVER`: `whatsapp_bridge` (recommended for WhatsApp **group chats**) or `meta_cloud` (individual contacts only)
   - For `whatsapp_bridge`: `WA_BRIDGE_PROVIDER` (`whapi`, `green_api`, `evolution`, or `custom`), `WA_BRIDGE_URL`, `WA_BRIDGE_TOKEN`
   - For `meta_cloud`: `META_PHONE_NUMBER_ID`, `META_ACCESS_TOKEN`
   - Optional backups: `DISCORD_WEBHOOK_URL`, or `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID`

Once armed, `worker.js` has **zero cancel, pause, or delete endpoints**.
