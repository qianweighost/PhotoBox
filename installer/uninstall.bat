@echo off
chcp 65001 >nul
set "DST=%LOCALAPPDATA%\PhotoBox"
echo ============================================
echo  PhotoBox 卸载
echo  注意：只删除索引数据库和缩略图缓存，
echo  你的照片文件不会被删除或修改。
echo ============================================
echo.
set /p CONF=确认卸载？输入 YES 继续：
if /i not "%CONF%"=="YES" ( echo 已取消。 & pause & exit /b 0 )

taskkill /F /IM PhotoBox.exe >nul 2>&1
timeout /t 1 >nul

powershell -NoProfile -Command "$f=[IO.Path]::Combine([Environment]::GetFolderPath('Desktop'),'PhotoBox.lnk'); if(Test-Path $f){Remove-Item $f -Force}"
rmdir /s /q "%DST%"
echo 卸载完成。
pause
