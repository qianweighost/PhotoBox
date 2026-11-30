# -*- coding: utf-8 -*-
"""PhotoBox 静默安装器（windowed，无任何窗口）。

由 IExpress 解压后运行：与本 exe 同目录应有 payload.zip。
流程：解压 payload 到 %LOCALAPPDATA% → 建桌面快捷方式 → 启动 PhotoBox → 退出。
所有状态写入 %TEMP%\\photobox-setup.log，出错也静默记录。
"""
import os
import sys
import traceback
import zipfile

if sys.stdout is None:
    sys.stdout = open(os.devnull, "w")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w")

LOG = os.path.join(os.environ.get("TEMP", os.getcwd()), "photobox-setup.log")


def log(msg):
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(str(msg) + "\n")
    except Exception:
        pass


def here():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def make_shortcut(exe_path, workdir, ico_path):
    from win32com.client import Dispatch

    shell = Dispatch("WScript.Shell")
    desktop = shell.SpecialFolders("Desktop")
    lnk = shell.CreateShortcut(os.path.join(desktop, "PhotoBox.lnk"))
    lnk.TargetPath = exe_path
    lnk.WorkingDirectory = workdir
    lnk.Description = "PhotoBox - Local AI Photo Album"
    if ico_path and os.path.exists(ico_path):
        lnk.IconLocation = ico_path
    lnk.Save()


def _tray_ok() -> bool:
    """检测 PhotoBox 的托盘图标窗口是否真的建起来了。"""
    try:
        import ctypes
        from ctypes import wintypes

        u = ctypes.windll.user32
        k = ctypes.windll.kernel32
        found = [False]

        cb_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def proc(hwnd, _):
            cls = ctypes.create_unicode_buffer(128)
            u.GetClassNameW(hwnd, cls, 128)
            if "SystemTrayIcon" not in cls.value:
                return True
            pid = wintypes.DWORD()
            u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            hp = k.OpenProcess(0x1000, False, pid.value)
            if hp:
                buf = ctypes.create_unicode_buffer(512)
                size = wintypes.DWORD(512)
                if k.QueryFullProcessImageNameW(hp, 0, buf, ctypes.byref(size)):
                    if os.path.basename(buf.value).lower() == "photobox.exe":
                        found[0] = True
                k.CloseHandle(hp)
            return not found[0]

        u.EnumWindows(cb_type(proc), 0)
        return found[0]
    except Exception:
        log("tray check failed:\n" + traceback.format_exc())
        return False


def _refresh_tray() -> None:
    """通知资源管理器重建通知区域，解决升级后托盘图标偶发消失。"""
    try:
        import ctypes

        u = ctypes.windll.user32
        u.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "TraySettings", 0x0002, 3000, None)
        # 让托盘程序重新注册图标：解决强制结束旧实例后新图标不显示的问题
        msg = u.RegisterWindowMessageW("TaskbarCreated")
        u.SendMessageTimeoutW(0xFFFF, msg, 0, 0, 0x0002, 3000, None)
    except Exception:
        log("tray refresh failed:\n" + traceback.format_exc())


def run():
    log("=== setup start ===")
    src_dir = here()
    payload = os.path.join(src_dir, "payload.zip")
    log("payload: %s exists=%s" % (payload, os.path.exists(payload)))
    local = os.environ.get("LOCALAPPDATA") or os.path.join(
        os.environ.get("USERPROFILE", ""), "AppData", "Local"
    )
    exe_path = os.path.join(local, "PhotoBox", "PhotoBox.exe")

    # 0. 先结束正在运行的应用，否则 exe/dll 被占用会导致解压失败（升级场景）
    try:
        import subprocess
        import time

        subprocess.run(["taskkill", "/IM", "PhotoBox.exe", "/F"],
                       capture_output=True, timeout=15)
        time.sleep(1.2)
        log("stopped running PhotoBox (if any)")
    except Exception:
        log("stop running instance failed:\n" + traceback.format_exc())

    # 1. 解压（exclude data 已在打包阶段处理）
    with zipfile.ZipFile(payload) as z:
        z.extractall(local)
    log("extracted to %s" % local)
    if not os.path.exists(exe_path):
        raise RuntimeError("PhotoBox.exe not found after extract: " + exe_path)

    # 2. 桌面快捷方式
    try:
        make_shortcut(exe_path, os.path.dirname(exe_path),
                      os.path.join(os.path.dirname(exe_path), "photobox.ico"))
        log("shortcut created")
    except Exception:
        log("shortcut failed:\n" + traceback.format_exc())

    # 3. 启动应用（DETACHED_PROCESS，完全脱离安装器）
    import subprocess

    creation = 0x00000008  # DETACHED_PROCESS

    def launch():
        return subprocess.Popen([exe_path], cwd=os.path.dirname(exe_path),
                                creationflags=creation, close_fds=True)

    launch()
    log("launched PhotoBox.exe")

    # 4. 托盘兜底：升级时旧实例被强制结束，通知区域偶尔不显示新图标
    import time
    time.sleep(4)
    _refresh_tray()
    log("tray refresh broadcast done")
    time.sleep(2)
    if not _tray_ok():
        log("tray still missing, relaunching app once")
        try:
            subprocess.run(["taskkill", "/IM", "PhotoBox.exe", "/F"],
                           capture_output=True, timeout=15)
        except Exception:
            pass
        time.sleep(1.5)
        launch()
        time.sleep(3)
        log("tray after relaunch: %s" % _tray_ok())
    else:
        log("tray icon confirmed")
    log("=== setup done ===")


if __name__ == "__main__":
    try:
        run()
    except Exception:
        log("FATAL:\n" + traceback.format_exc())
