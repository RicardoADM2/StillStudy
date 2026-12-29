Write-Host "Installing Playwright + Chromium for free local WhatsApp Web group sending..." -ForegroundColor Cyan
python -m pip install --upgrade playwright
if ($LASTEXITCODE -ne 0) {
    Write-Host "pip install playwright failed." -ForegroundColor Red
    exit 1
}
python -m playwright install chromium
if ($LASTEXITCODE -ne 0) {
    Write-Host "playwright install chromium failed." -ForegroundColor Red
    exit 1
}
Write-Host ""
Write-Host "Opening WhatsApp Web once so you can scan the QR code and persist the session..." -ForegroundColor Cyan
python -c "from pathlib import Path; from playwright.sync_api import sync_playwright; p = Path('data/wa_profile'); p.mkdir(parents=True, exist_ok=True); sp = sync_playwright().start(); ctx = sp.chromium.launch_persistent_context(str(p.resolve()), headless=False); page = ctx.pages[0] if ctx.pages else ctx.new_page(); page.goto('https://web.whatsapp.com'); input('Scan the QR code in Chromium, wait for your chats to load, then press ENTER here to save... '); ctx.close(); sp.stop()"
Write-Host "WhatsApp Web session saved to data/wa_profile." -ForegroundColor Green
