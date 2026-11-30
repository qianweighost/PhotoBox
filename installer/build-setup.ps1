# PhotoBox - build single-file EXE installer (no admin required)
# Uses Windows built-in IExpress; output: installer\PhotoBox-Setup.exe
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$root = Split-Path $PSScriptRoot -Parent
$dist = Join-Path $root 'dist\PhotoBox'
if (-not (Test-Path $dist)) { throw "missing $dist - run PyInstaller first" }

$stage = Join-Path $env:TEMP ("PhotoBoxSetup_" + [guid]::NewGuid().ToString('N').Substring(0, 8))
New-Item -ItemType Directory -Force -Path $stage | Out-Null
Write-Host "Build stage: $stage"

# 1. payload.zip = dist + uninstall.bat（排除 data/，避免把测试数据库带进安装包覆盖用户真实索引）
Copy-Item -Path $dist -Destination (Join-Path $stage 'PhotoBox') -Recurse -Force
$stageData = Join-Path $stage 'PhotoBox\data'
if (Test-Path $stageData) { Remove-Item -LiteralPath $stageData -Recurse -Force }
Copy-Item -Path (Join-Path $PSScriptRoot 'uninstall.bat') -Destination (Join-Path $stage 'PhotoBox\uninstall.bat') -Force
$payload = Join-Path $stage 'payload.zip'
Write-Host 'Compressing payload (about 400 MB, this takes a minute)...'
Compress-Archive -Path (Join-Path $stage 'PhotoBox') -DestinationPath $payload -Force
Write-Host ("payload.zip: {0} MB" -f [math]::Round((Get-Item $payload).Length / 1MB, 1))

# 2. bootstrap.bat (no admin): extract payload to %LOCALAPPDATA%, shortcut at %LOCALAPPDATA%\PhotoBox\PhotoBox.exe
$bootstrap = Join-Path $stage 'bootstrap.bat'
$bootstrapText = @'
@echo off
echo Installing PhotoBox - extracting, please wait...
set "DEST=%LOCALAPPDATA%"
powershell -NoProfile -ExecutionPolicy Bypass -Command "Expand-Archive -LiteralPath '%~dp0payload.zip' -DestinationPath ([Environment]::GetFolderPath('LocalApplicationData')) -Force"
if errorlevel 1 ( echo Extract failed. & pause & exit /b 1 )
if not exist "%DEST%\PhotoBox\PhotoBox.exe" ( echo Install layout error. & pause & exit /b 1 )
powershell -NoProfile -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([IO.Path]::Combine([Environment]::GetFolderPath('Desktop'),'PhotoBox.lnk')); $s.TargetPath='%DEST%\PhotoBox\PhotoBox.exe'; $s.WorkingDirectory='%DEST%\PhotoBox'; $s.Description='PhotoBox - Local AI Photo Album'; $s.Save()"
start "" "%DEST%\PhotoBox\PhotoBox.exe"
echo.
echo PhotoBox installed! Browser will open at http://127.0.0.1:8686
echo Uninstall: %DEST%\PhotoBox\uninstall.bat
timeout /t 6 >nul
'@
Set-Content -Path $bootstrap -Value $bootstrapText -Encoding ASCII
# IExpress/cmd 要求 CRLF 行尾（here-string 内嵌 LF 会导致运行时 AppLaunched 解析失败）
foreach ($f in @($bootstrap)) {
    $t = [IO.File]::ReadAllText($f)
    $t = $t -replace "`r`n", "`n" -replace "`n", "`r`n"
    [IO.File]::WriteAllText($f, $t, [System.Text.Encoding]::ASCII)
}

# 3. IExpress SED (proven template)
$target = Join-Path $root 'installer\PhotoBox-Setup.exe'
$sed = Join-Path $stage 'setup.sed'
$sedText = @"
[Version]
Class=IEXPRESS
SEDVersion=3
[Options]
PackagePurpose=InstallApp
ShowInstallProgramWindow=0
HideExtractAnimation=1
UseLongFileName=1
InsideCompressed=0
CAB_FixedSize=0
CAB_ResvCodeSigning=0
RebootMode=N
InstallPrompt=%InstallPrompt%
DisplayLicense=%DisplayLicense%
FinishMessage=%FinishMessage%
TargetName=%TargetName%
FriendlyName=%FriendlyName%
AppLaunched=%AppLaunched%
PostInstallCmd=%PostInstallCmd%
AdminQuietInstCmd=%AdminQuietInstCmd%
UserQuietInstCmd=%UserQuietInstCmd%
SourceFiles=SourceFiles
[Strings]
InstallPrompt=
DisplayLicense=
FinishMessage=PhotoBox install complete!
TargetName=$target
FriendlyName=PhotoBox - Local AI Photo Album for Windows
AppLaunched=cmd /c bootstrap.bat
PostInstallCmd=
AdminQuietInstCmd=
UserQuietInstCmd=
FILE0="bootstrap.bat"
FILE1="payload.zip"
[SourceFiles]
SourceFiles0=$stage\
[SourceFiles0]
%FILE0%=
%FILE1%=
"@
# SED 必须逐行 CRLF；用数组 + Set-Content 保证行尾
$sedLines = $sedText -replace "`r`n", "`n" -split "`n"
Set-Content -Path $sed -Value $sedLines -Encoding ASCII

# 4. Build
Write-Host 'Running IExpress (building EXE, please wait)...'
$iexpress = Join-Path $env:WINDIR 'System32\iexpress.exe'
& $iexpress /N /Q /M $sed | Out-Null
if (Test-Path $target) {
    Write-Host ("OK: {0} ({1} MB)" -f $target, [math]::Round((Get-Item $target).Length / 1MB, 1))
} else {
    throw 'IExpress did not produce EXE. The dist folder can be distributed directly (run PhotoBox.exe).'
}
