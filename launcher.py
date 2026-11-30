# -*- coding: utf-8 -*-
"""PhotoBox 打包入口（PyInstaller，windowed）。"""
import os
import sys
import traceback

# windowed 下可能没有 stdout
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w")

# 抑制 Windows 系统级错误弹窗（如"程序已停止响应"、DLL 加载失败对话框）
try:
    import ctypes
    ctypes.windll.kernel32.SetErrorMode(0x0001 | 0x0002 | 0x0004 | 0x0008)  # SEM_* 全部静默
except Exception:
    pass


def run() -> None:
    try:
        from app.__main__ import main
        main()
    except Exception:
        try:
            from app import config
            log = os.path.join(config.data_dir(), "photobox.log")
        except Exception:
            log = os.path.join(os.path.dirname(sys.executable), "photobox-error.log")
        try:
            with open(log, "a", encoding="utf-8") as f:
                f.write("=== startup failed ===\n" + traceback.format_exc())
        except Exception:
            pass


if __name__ == "__main__":
    run()
