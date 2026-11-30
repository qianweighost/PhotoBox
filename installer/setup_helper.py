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
    subprocess.Popen([exe_path], cwd=os.path.dirname(exe_path),
                     creationflags=creation, close_fds=True)
    log("launched PhotoBox.exe")
    log("=== setup done ===")


if __name__ == "__main__":
    try:
        run()
    except Exception:
        log("FATAL:\n" + traceback.format_exc())
