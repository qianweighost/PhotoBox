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
Copy-Item -Path (Join-Path $PSScriptRoot 'photobox.ico') -Destination (Join-Path $stage 'PhotoBox\photobox.ico') -Force
$payload = Join-Path $stage 'payload.zip'
Write-Host 'Compressing payload (about 400 MB, this takes a minute)...'
Compress-Archive -Path (Join-Path $stage 'PhotoBox') -DestinationPath $payload -Force
Write-Host ("payload.zip: {0} MB" -f [math]::Round((Get-Item $payload).Length / 1MB, 1))

# 2. 静默安装器：windowed GUI exe（无 cmd 窗口、无 IExpress 参数解析问题）
#    setup_helper.exe 由 PyInstaller 预先打包，负责解压 payload + 建快捷方式 + 启动应用
$helper = Join-Path $PSScriptRoot 'dist\setup_helper.exe'
if (-not (Test-Path $helper)) { throw "missing $helper - run PyInstaller setup_helper.spec first" }
Copy-Item -Path $helper -Destination (Join-Path $stage 'setup_helper.exe') -Force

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
AppLaunched=setup_helper.exe
PostInstallCmd=
AdminQuietInstCmd=
UserQuietInstCmd=
FILE0="setup_helper.exe"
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
