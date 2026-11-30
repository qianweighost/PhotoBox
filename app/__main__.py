# -*- coding: utf-8 -*-
"""PhotoBox 入口：python -m app / 打包后 exe。

一键静默启动：
- 无命令行窗口（打包时 console=False）；stdout/stderr 重定向到 data/photobox.log
- 已有实例在监听 → 直接打开浏览器并退出（不报错、不占第二个端口）
- 等服务真正就绪再打开浏览器，避免"无法访问"的假死观感
- 系统托盘常驻：双击/菜单打开相册、重新扫描、退出
"""
import os
import socket
import sys
import threading
import time
import webbrowser

# windowed 模式下 sys.stdout/stderr 可能为 None，先兜底再重定向到日志
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w")

from . import config, db


def _setup_log() -> None:
    try:
        log_path = os.path.join(config.data_dir(), "photobox.log")
        f = open(log_path, "a", encoding="utf-8", buffering=1)
        sys.stdout = f
        sys.stderr = f
    except Exception:
        pass


def _port_open(port: int) -> bool:
    s = socket.socket()
    s.settimeout(0.3)
    try:
        return s.connect_ex(("127.0.0.1", port)) == 0
    finally:
        s.close()


def _wait_ready(port: int, timeout: float = 30.0) -> bool:
    import urllib.request
    deadline = time.monotonic() + timeout
    url = f"http://127.0.0.1:{port}/api/status"
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1) as r:
                if r.status == 200:
                    return True
        except Exception:
            pass
        time.sleep(0.2)
    return False


def _open_browser(port: int) -> None:
    try:
        # 带版本号查询串：升级后必然绕过浏览器旧缓存，直接拿到新界面
        webbrowser.open(f"http://127.0.0.1:{port}/?v={config.VERSION}")
    except Exception as e:
        print(f"[warn] open browser failed: {e}")


def main() -> None:
    _setup_log()
    port = config.PORT

    # 已有实例：直接复用，秒开浏览器后退出（托盘仍在旧实例上）
    if _port_open(port):
        _open_browser(port)
        print("[info] existing instance detected, browser opened")
        return

    # 尽早导入服务：真正的端口监听在 uvicorn.run 之后
    import uvicorn
    from .server import app as fastapi_app

    db.init_db()
    host = config.HOST
    if db.get_setting("lan_bind", "0") == "1":
        host = "0.0.0.0"

    def _serve():
        try:
            uvicorn.run(fastapi_app, host=host, port=port, log_level="warning",
                        access_log=False)
        except Exception:
            import traceback
            traceback.print_exc()

    threading.Thread(target=_serve, daemon=True).start()
    if _wait_ready(port):
        _open_browser(port)
    else:
        print("[error] server did not become ready in time")

    # 主线程运行系统托盘（icon.run 阻塞）。托盘失败时回退到休眠保活。
    try:
        from .tray import create_tray
        icon = create_tray(port)
        print("[info] tray icon started")
        icon.run()  # 阻塞直到用户点「退出」
        print("[info] tray exit, stopping")
    except Exception:
        import traceback
        traceback.print_exc()
        print("[warn] tray unavailable, keeping alive via sleep")
        while True:
            time.sleep(3600)


if __name__ == "__main__":
    main()
