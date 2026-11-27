# -*- coding: utf-8 -*-
"""PhotoBox 入口：python -m app"""
import threading
import time
import webbrowser

import uvicorn

from . import config, db
from .server import app as fastapi_app


def main() -> None:
    db.init_db()
    host = config.HOST
    if db.get_setting("lan_bind", "0") == "1":
        host = "0.0.0.0"

    def _open_browser():
        time.sleep(1.2)
        webbrowser.open(f"http://127.0.0.1:{config.PORT}/")

    threading.Thread(target=_open_browser, daemon=True).start()
    uvicorn.run(fastapi_app, host=host, port=config.PORT, log_level="warning")


if __name__ == "__main__":
    main()
