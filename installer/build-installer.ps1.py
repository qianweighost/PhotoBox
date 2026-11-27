# -*- coding: utf-8 -*-
"""生成 PhotoBox-Setup.exe（IExpress 自解压安装器）。
先运行 PyInstaller 产出 dist\\PhotoBox，再运行本脚本。"""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # NativePhotos
DIST = os.path.join(ROOT, "dist", "PhotoBox")
INSTALLER = os.path.join(ROOT, "installer")
STAGE = os.path.join(INSTALLER, "stage")
SED = os.path.join(INSTALLER, "PhotoBox-Setup.sed")
OUT = os.path.join(INSTALLER, "PhotoBox-Setup.exe")


def main() -> None:
    if not os.path.isdir(DIST):
        print("缺少 dist\\PhotoBox，请先运行 PyInstaller 构建")
        sys.exit(1)
    os.makedirs(STAGE, exist_ok=True)
    # payload 清单
    files = []
    for base, dirs, names in os.walk(DIST):
        for n in names:
            files.append(os.path.join(base, n))
    for n in ("install.bat", "uninstall.bat"):
        files.append(os.path.join(INSTALLER, n))

    iexpress_root = os.path.dirname(os.path.abspath(sys.executable))
    # IExpress SED 用相对包内路径：把 stage 作为 SourceFiles0 根，复制结构
    payload_lines = []
    for f in files:
        if f.startswith(DIST):
            rel = os.path.relpath(f, DIST)
        else:
            rel = os.path.basename(f)
        payload_lines.append(rel)
    # 生成 SED（Version 与字段名必须按 IExpress 要求）
    file_list = "\n".join(payload_lines)
    sed = f"""[Version]
Class=IEXPRESS
SEDVersion=5.0
PackageName=PhotoBox-Setup.exe
InstalledSize=0
InstallLocation=
SourceFiles0={STAGE}\\

[SourceFiles0]
{file_list}

[Deployment]
InstallPrompt=
DisplayLicense=
FinishMessage=PhotoBox 安装完成！
TargetName=%LOCALAPPDATA%\\PhotoBoxStage
AppLaunched=install.bat
PostInstallCmd=<None>
AdminQuietInstCmd=
UserQuietInstCmd=
SourceFiles=SourceFiles0
"""
    # 复制 payload 到 stage（保持相对结构）
    import shutil
    for f in files:
        if f.startswith(DIST):
            rel = os.path.relpath(f, DIST)
        else:
            rel = os.path.basename(f)
        dst = os.path.join(STAGE, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(f, dst)

    with open(SED, "w", encoding="gbk", errors="replace") as fh:
        fh.write(sed)
    print("运行 IExpress ...")
    iexpress = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "System32", "iexpress.exe")
    rc = subprocess.run([iexpress, "/N", "/Q", SED]).returncode
    print("IExpress rc =", rc, "| 输出:", OUT, os.path.exists(OUT))
    if os.path.exists(OUT):
        print("大小: %.1f MB" % (os.path.getsize(OUT) / 1048576))


if __name__ == "__main__":
    main()
