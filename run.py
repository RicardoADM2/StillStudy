from __future__ import annotations

import os
import webbrowser
import threading
import time

import uvicorn

from stillstudy.server import create_app


def _open_browser_later(url: str) -> None:
    time.sleep(1.2)
    try:
        webbrowser.open(url)
    except Exception:
        pass


if __name__ == "__main__":
    host = os.environ.get("STILLSTUDY_HOST", "127.0.0.1")
    port = int(os.environ.get("STILLSTUDY_PORT", "8765"))
    url = f"http://{host}:{port}"
    print(f"StillStudy running at {url}")
    if os.environ.get("STILLSTUDY_NO_BROWSER") != "1":
        threading.Thread(target=_open_browser_later, args=(url,), daemon=True).start()
    app = create_app(start_background_loop=True)
    uvicorn.run(app, host=host, port=port, log_level="warning")
