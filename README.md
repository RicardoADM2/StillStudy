# StillStudy

A local-first **ML study verification engine**, **zero-bypass accountability contract lock**, and **remote Cloudflare dead-man's switch** with automated WhatsApp failure dispatch. Built in Python (FastAPI, scikit-learn, OpenCV, `mss`), a Chromium Manifest V3 extension (Brave/Edge), zero-build HTML/CSS/JS, and a standalone Cloudflare Worker.

---

## Architecture

```text
Desktop & Browser Sensors                   Optional Remote Layer
  ├─ Win32 foreground app & idle time         Cloudflare Worker (cron: * * * * *)
  ├─ mss.MSS screen delta & edge density        ├─ STILLSTUDY_KV (active contract)
  ├─ Brave/Edge MV3 Extension (tab URL/title)   ├─ No cancel / edit / delete route
  └─ OpenCV Haar webcam check (every 15s)       └─ Fires WhatsApp even if PC is off
                │                                        ▲
                ▼                                        │ 30s heartbeats
    StudyMLJudge (hybrid classifier)                     │
      ├─ Explicit allowlist / blocklist rules            │
      ├─ TF-IDF (1-2 gram) + LogisticRegression          │
      ├─ Screen + webcam desk-presence fusion            │
      └─ Optional Gemini / OpenAI Vision LLM             │
                │                                        │
                ▼                                        │
    StudyEngine (5s loop + SQLite + HMAC-SHA256) ────────┘
      ├─ Monotonic clock anti-tamper guard
      ├─ 403 CONTRACT_LOCKED mutation freeze
      └─ On deadline miss → Multi-Driver WhatsApp Dispatcher
            ├─ whatsapp_bridge (Whapi / Green-API / Evolution / custom — groups + contacts)
            ├─ whatsapp_web    (Playwright local session — free groups + contacts)
            └─ meta_cloud      (Official Meta API — individual contacts only)
            (+ optional Discord webhook / Telegram Bot backups)
```

---

## Core Components

### 1. Hybrid ML Study Classifier (`stillstudy/ml_judge.py`)
- **Text & context pipeline:** `TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True)` → class-balanced `LogisticRegression(C=3.0)`, initialized on 135 built-in university Physics, Math, CS, and distraction examples (distinguishing technical lectures, PDFs, LaTeX, code, and coursework tabs from shorts, social feeds, streaming, games, and shopping).
- **Deterministic rule guards:** Explicit domain/app blocklists short-circuit to non-studying (`p = 0.02`); allowlisted study domains/apps establish baseline study scores (`>= 0.88`).
- **Online feedback retraining:** New labeled samples can be added via the dashboard (`POST /api/ml/feedback`) while unlocked, retraining and persisting `data/study_model.joblib`. Locked out with `403` during active contracts.
- **Screen + Webcam desk-presence fusion:**
  - **`SCREEN` credit:** Study content classified above threshold **and** active OS/browser input, screen delta, or face presence.
  - **`WEBCAM_DESK` credit:** In `screen_and_webcam` mode, when the screen is idle on a neutral/study surface (not an active distraction), OpenCV Haar frontal/profile face detection or lower-frame desk motion credits offline paper/textbook studying.
  - **Optional Vision LLM override:** When configured with a Gemini or OpenAI API key, periodically evaluates in-memory screen/webcam JPEGs to resolve ambiguous cases and veto phone scrolling.

> **Model scope & limitations:** The local `TF-IDF + LogisticRegression` model is a lightweight metadata/title classifier—not a deep vision transformer or CNN—so it relies on accurate window titles, browser URLs, and OpenCV Haar desk heuristics unless the optional Vision LLM judge is enabled.

### 2. Zero-Bypass Contract Engine (`stillstudy/engine.py`, `stillstudy/database.py`)
- **3.5-second hold-to-lock:** Arms a contract specifying subject, target study hours, deadline window, and tracking mode (`screen_and_webcam` or `screen_only`), snapshotting recipients and the penalty template at lock time.
- **Strict immutability:** Once `ACTIVE`, `PUT /api/config`, `POST /api/ml/feedback`, `POST /api/dispatch/test`, `DELETE /api/contract`, and `POST /api/contract/cancel` all return HTTP **`403`**.
- **Anti-clock-tamper:** `effective_remaining_seconds()` evaluates the stricter of wall-clock time and monotonic uptime; rolling back the Windows system clock cannot extend the deadline. Contracts are signed with HMAC-SHA256 in SQLite (`WAL` mode).
- **Boot recovery:** Restarting the process after a missed deadline immediately triggers the failure dispatcher on startup.

### 3. Remote Dead-Man's Switch (`cloudflare_worker/worker.js`)
A local PC script cannot fire if the machine is powered off or the process is killed. Deploying the included zero-dependency Cloudflare Worker moves enforcement to the edge:
- `POST /contract/lock` stores the contract in `STILLSTUDY_KV` (refuses overwrite while active).
- `POST /contract/heartbeat` accepts monotonic study-progress updates only.
- A `* * * * *` Cron Trigger fires WhatsApp (via `whatsapp_bridge` or `meta_cloud`) and optional Discord/Telegram backups the moment `Date.now() >= deadline_at_ms` if verified hours fall short.
- Contains **no cancel, pause, or delete endpoint**.

### 4. WhatsApp Delivery Drivers (`stillstudy/dispatcher.py`)

| Driver | Group Chats | Individual Contacts | Runs on Cloudflare Edge | Notes |
| --- | :---: | :---: | :---: | --- |
| **`whatsapp_bridge`** | Yes (`...@g.us`) | Yes | Yes | Supports Whapi.cloud, Green-API, Evolution API, or custom JSON webhook. Recommended for group accountability. |
| **`whatsapp_web`** | Yes (exact name) | Yes (exact name) | No (local PC) | Free local Playwright Chromium session via `scripts/install_whatsapp_web.ps1`. Machine must stay awake at deadline. |
| **`meta_cloud`** | **No** | Yes (E.164 digits) | Yes | Official Meta Graph API v21.0 restricts delivery to individual phone numbers; group JIDs are rejected with an explicit error. |

Optional backup channels: **Discord webhook** and **Telegram Bot API**.

---

## Repository Structure

| Path | Responsibility |
| --- | --- |
| `run.py` / `start_stillstudy.bat` | Entrypoint launching the FastAPI server (`127.0.0.1:8765`) and background monitor loop. |
| `stillstudy/models.py` | Pydantic schemas for configuration, telemetry, evaluation verdicts, contracts, and dispatch receipts. |
| `stillstudy/database.py` | SQLite persistence (`WAL`), HMAC-SHA256 contract signing, audit log, and `ContractLockedError` guards. |
| `stillstudy/sensors.py` | Win32 `ctypes` foreground window & `LASTINPUTINFO` idle tracking, `mss.MSS` screen capture, and periodic OpenCV Haar webcam detector. |
| `stillstudy/ml_judge.py` | `TF-IDF + LogisticRegression` classifier, rule overrides, online retraining, screen/webcam fusion, and optional Vision LLM judge. |
| `stillstudy/dispatcher.py` | Safe template formatter, 3 WhatsApp drivers, Discord/Telegram backup dispatch, and dry-run mode. |
| `stillstudy/cloud_sync.py` | Cloudflare Worker registration and heartbeat client. |
| `stillstudy/engine.py` | 5-second monitoring loop, monotonic clock guard, expiration watchdog, and contract finalizer. |
| `stillstudy/server.py` | FastAPI REST API + static dashboard serving + CORS for the Chromium extension. |
| `stillstudy/web/` | Pure `#000000` OLED void dashboard (`index.html`, `styles.css`, `app.js`) with live age clock, hold-to-lock bar, config tabs, and audit feed. |
| `extension/` | Manifest V3 extension for Brave and Edge (`manifest.json`, `background.js`, `content.js`, `popup.html`, `popup.js`). |
| `cloudflare_worker/` | Edge dead-man's switch (`worker.js`, `wrangler.toml`, `DEPLOY.md`). |
| `scripts/install_whatsapp_web.ps1` | Optional one-time Playwright + Chromium installer and WhatsApp Web QR login helper. |
| `tests/test_stillstudy.py` | Pytest suite covering ML accuracy, sensor fusion, zero-bypass `403` locks, clock tampering, dispatch payloads, and online retraining. |

---

## REST API Summary

| Method & Path | Behavior |
| --- | --- |
| `GET /api/state` | Returns masked configuration, active contract telemetry, latest ML verdict, extension link status, and recent audit log. |
| `PUT /api/config` | Updates configuration while unlocked (**`403 CONTRACT_LOCKED`** when active). |
| `POST /api/contract/lock` | Locks a contract, snapshots recipients/template, and optionally registers with Cloudflare Worker. |
| `DELETE /api/contract` / `POST /api/contract/cancel` | Always returns **`403 ZERO_BYPASS_NO_CANCEL`**. |
| `POST /api/browser-telemetry` | Receives active tab metadata and interaction timestamp from the Chromium extension. |
| `POST /api/ml/predict` | Evaluates arbitrary `(app, window_title, tab_url, tab_title)` input against the classifier. |
| `POST /api/ml/feedback` | Appends a labeled sample and retrains the model (**`403 CONTRACT_LOCKED`** when active). |
| `POST /api/dispatch/test` | Executes a dry-run or live WhatsApp test message (**`403 CONTRACT_LOCKED`** when active). |
| `GET /api/history` | Lists past contracts, verified totals, and dispatch receipts. |

---

## Privacy & Local Data

- **No keystroke logging:** `extension/content.js` only emits throttled interaction timestamps on mouse, scroll, click, and key events—never characters or form input.
- **In-memory media only:** Screen captures and webcam frames are processed strictly in RAM for delta/face detection (or optional Vision API payloads) and are never written to disk.
- **Local secrets:** API keys, SQLite history (`data/stillstudy.db`), trained weights (`data/study_model.joblib`), and browser profiles (`data/wa_profile/`) are excluded via `.gitignore`.

---

## Quick Start

### 1. Install & Launch
```powershell
pip install -r requirements.txt
python run.py
# Or double-click start_stillstudy.bat
```
Dashboard opens at `http://127.0.0.1:8765`.

### 2. Load the Brave / Edge Extension
1. Open `brave://extensions` or `edge://extensions`.
2. Enable **Developer mode** → **Load unpacked** → select `extension/`.

### 3. Configure WhatsApp & Test
1. Choose `whatsapp_bridge` (groups + contacts), `whatsapp_web` (run `scripts\install_whatsapp_web.ps1` once), or `meta_cloud` (contacts only).
2. Add recipients, customize the failure template, and click **DRY-RUN TEST** before sending any real ping.
3. *(Optional)* Deploy `cloudflare_worker/worker.js` using [cloudflare_worker/DEPLOY.md](cloudflare_worker/DEPLOY.md) for off-PC deadline enforcement.

### 4. Run Tests
```powershell
python -m pytest -v tests/test_stillstudy.py
```

---

## Technical Requirements

- **OS:** Windows 10/11 (live `GetForegroundWindow`, `LASTINPUTINFO`, and `mss.MSS` screen capture require an interactive desktop session).
- **Python:** 3.10+ (tested on Python 3.12).
- **Browser:** Any Chromium browser supporting Manifest V3 (tested for Brave and Microsoft Edge).
- **Webcam:** Optional; used when `screen_and_webcam` mode is selected (camera handle is released immediately after each periodic sample).
