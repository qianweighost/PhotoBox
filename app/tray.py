# -*- coding: utf-8 -*-
"""系统托盘图标（pystray + pywin32 后端，无需 tkinter）。

- 双击托盘图标 / 菜单「打开相册」→ 打开浏览器
- 菜单「重新扫描」→ 触发后台扫描
- 菜单「退出」→ 停止托盘并结束进程（uvicorn 守护线程随之退出）
"""
import urllib.request
import webbrowser


def make_image():
    """用 PIL 动态生成相册图标，避免依赖外部 ico 文件。"""
    from PIL import Image, ImageDraw

    s = 64
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # 蓝色圆角底板
    d.rounded_rectangle([3, 9, 61, 55], radius=9, fill=(37, 99, 235, 255))
    # 白色相框
    d.rounded_rectangle([12, 17, 52, 47], radius=4, fill=(255, 255, 255, 255))
    # 镜头：外圈蓝、内白点
    d.ellipse([24, 23, 40, 39], fill=(37, 99, 235, 255))
    d.ellipse([29, 28, 35, 34], fill=(255, 255, 255, 255))
    return img


def create_tray(port: int, on_exit=None):
    """创建托盘图标对象。on_exit 在退出前调用（可选）。"""
    import pystray

    from . import config

    url = f"http://127.0.0.1:{port}/?v={config.VERSION}"

    def open_album(icon=None, item=None):
        try:
            webbrowser.open(url)
        except Exception:
            pass

    def rescan(icon=None, item=None):
        try:
            req = urllib.request.Request(f"http://127.0.0.1:{port}/api/scan", data=b"", method="POST")
            urllib.request.urlopen(req, timeout=5)
        except Exception:
            pass

    def quit_app(icon=None, item=None):
        if on_exit:
            try:
                on_exit()
            except Exception:
                pass
        icon.stop()

    menu = pystray.Menu(
        pystray.MenuItem("打开相册", open_album, default=True),
        pystray.MenuItem("重新扫描", rescan),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("退出", quit_app),
    )
    return pystray.Icon("PhotoBox", make_image(), f"PhotoBox 本地相册 (:{port})", menu)
