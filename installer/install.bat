@echo off
rem PhotoBox 原生安装（无需管理员权限）
chcp 65001 >nul
set "SRC=%~dp0PhotoBox"
set "DST=%LOCALAPPDATA%\PhotoBox"

echo [1/3] 复制程序文件到 %DST% ...
if not exist "%SRC%" (
  echo 错误：找不到 %SRC%，安装包不完整。
  pause & exit /b 1
)
robocopy "%SRC%" "%DST%" /E /NFL /NDL /NJH /NJS /NP >nul
if errorlevel 8 ( echo 复制失败 & pause & exit /b 1 )

echo [2/3] 创建桌面快捷方式 ...
powershell -NoProfile -Command ^
  "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([IO.Path]::Combine([Environment]::GetFolderPath('Desktop'),'PhotoBox.lnk')); $s.TargetPath='%DST%\PhotoBox.exe'; $s.WorkingDirectory='%DST%'; $s.Description='PhotoBox 本地AI相册'; $s.Save()"

echo [3/3] 启动 PhotoBox ...
start "" "%DST%\PhotoBox.exe"

echo.
echo 安装完成！浏览器将自动打开 http://127.0.0.1:8686
echo 卸载：运行 %DST%\uninstall.bat
timeout /t 5 >nul
