<#
.SYNOPSIS
    一条命令把 JunkCleaner 打成能双击运行的本地 exe。

.DESCRIPTION
    流程固定五步：清旧产物 → compileall 语法检查 → PyInstaller → 复制到 dist\ → 打印体积与耗时。
    默认单文件 dist\JunkCleaner.exe；-OneDir 出目录版 dist\JunkCleaner\（整个文件夹一起分发）。
    -Console 出控制台版（dist\JunkCleaner-console.exe），专门用来在 cmd 里看 traceback：
    窗口版一旦抛异常，PyInstaller 会往用户桌面弹英文模态框，验收不该拿它当试验品。
    pyc 统一写 build\pycache，不往源码目录里丢 __pycache__。

.PARAMETER OneDir
    目录模式（PyInstaller --onedir）。启动快、pythonnet/WebView2 的原生文件都在旁边，
    代价是分发的是一个文件夹，不是单个 exe。

.PARAMETER Console
    控制台版（console=True）。产物带 -console 后缀，不覆盖窗口版；排错和自动验收都用它。

.PARAMETER Python
    用哪个解释器构建，默认 PATH 里的 python。

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\scripts\build-exe.ps1

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\scripts\build-exe.ps1 -OneDir -Console

.NOTES
    退出码：0 成功 / 2 缺文件或缺解释器 / 3 语法检查失败 / 4 PyInstaller 失败 / 5 产物缺失。
#>
[CmdletBinding()]
param(
    [switch]$OneDir,
    [switch]$Console,
    [string]$Python = "python"
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$spec = Join-Path $root "packaging\JunkCleaner.spec"
$versionInfo = Join-Path $root "packaging\version_info.txt"
$buildRoot = Join-Path $root "build"
$workDir = Join-Path $buildRoot "pyinstaller-work"
$stageDist = Join-Path $buildRoot "pyinstaller-dist"
$pycacheRoot = Join-Path $buildRoot "pycache"
$distDir = Join-Path $root "dist"
$mode = if ($OneDir) { "onedir" } else { "onefile" }
$variant = if ($Console) { "JunkCleaner-console" } else { "JunkCleaner" }
$onefileExe = Join-Path $distDir "$variant.exe"
$onedirDir = Join-Path $distDir $variant

function Step([int]$n, [string]$text) {
    Write-Host ("[{0}/5] {1}" -f $n, $text)
}

function Fail([int]$code, [string]$text) {
    Write-Host $text -ForegroundColor Red
    exit $code
}

$clock = [System.Diagnostics.Stopwatch]::StartNew()
Write-Host ("JunkCleaner 打包：{0} / {1} 模式，Python = {2}" -f $variant, $mode, $Python)

if (-not (Test-Path $spec)) { Fail 2 ("缺少 spec：{0}" -f $spec) }
if (-not (Test-Path $versionInfo)) { Fail 2 ("缺少版本信息：{0}" -f $versionInfo) }
if (-not (Get-Command $Python -ErrorAction SilentlyContinue)) { Fail 2 ("找不到 Python 解释器：{0}" -f $Python) }

# ---------------------------------------------------------------- 1. 清旧产物
$targetName = if ($OneDir) { "$variant\" } else { "$variant.exe" }
Step 1 ("清理旧产物（build\pyinstaller-*、build\pycache、dist\{0}）" -f $targetName)
foreach ($path in @($workDir, $stageDist, $pycacheRoot)) {
    if (Test-Path $path) { Remove-Item $path -Recurse -Force }
}
if (-not (Test-Path $distDir)) { New-Item -ItemType Directory -Path $distDir | Out-Null }
# 同一个变体只留一种形态，避免 dist 里同时躺着 exe 和文件夹、验货时拿错
if (Test-Path $onefileExe) { Remove-Item $onefileExe -Force }
if (Test-Path $onedirDir) { Remove-Item $onedirDir -Recurse -Force }

# ---------------------------------------------------------------- 2. 语法检查
Step 2 "compileall 语法检查（pyc 写 build\pycache，不落源码目录）"
$env:PYTHONPYCACHEPREFIX = $pycacheRoot
& $Python -m compileall -q -f cli.py JunkCleaner.pyw junkcleaner
if ($LASTEXITCODE -ne 0) { Fail 3 ("compileall 失败，退出码 {0}" -f $LASTEXITCODE) }

# ---------------------------------------------------------------- 3. PyInstaller
Step 3 ("PyInstaller 构建（{0} / {1}）" -f $mode, $(if ($Console) { "console" } else { "windowed" }))
if ($OneDir) { $env:JC_ONEDIR = "1" } else { Remove-Item Env:\JC_ONEDIR -ErrorAction SilentlyContinue }
if ($Console) { $env:JC_CONSOLE = "1" } else { Remove-Item Env:\JC_CONSOLE -ErrorAction SilentlyContinue }
& $Python -m PyInstaller --noconfirm --clean --distpath $stageDist --workpath $workDir $spec
if ($LASTEXITCODE -ne 0) {
    Fail 4 ("PyInstaller 失败，退出码 {0}；日志见 build\pyinstaller-work\build\*.log" -f $LASTEXITCODE)
}

# ---------------------------------------------------------------- 4. 复制到 dist
Step 4 "把产物复制到 dist\"
if ($OneDir) {
    $stageApp = Join-Path $stageDist "JunkCleaner"
    if (-not (Test-Path (Join-Path $stageApp "JunkCleaner.exe"))) {
        Fail 5 ("PyInstaller 没有产出目录版 exe：{0}" -f (Join-Path $stageApp "JunkCleaner.exe"))
    }
    Copy-Item $stageApp $distDir -Recurse -Force
    if ((Split-Path -Leaf $onedirDir) -ne "JunkCleaner") {
        # 目录名跟着变体走，exe 名字保持 JunkCleaner.exe（版本信息里写的就是它）
        Rename-Item -Path (Join-Path $distDir "JunkCleaner") -NewName $variant -Force
    }
    $exePath = Join-Path $onedirDir "JunkCleaner.exe"
} else {
    $stageExe = Join-Path $stageDist "JunkCleaner.exe"
    if (-not (Test-Path $stageExe)) { Fail 5 ("PyInstaller 没有产出 exe：{0}" -f $stageExe) }
    Copy-Item $stageExe $onefileExe -Force
    $exePath = $onefileExe
}
if (-not (Test-Path $exePath)) { Fail 5 ("复制后仍找不到 exe：{0}" -f $exePath) }

# ---------------------------------------------------------------- 5. 汇总
Step 5 "完成"
$clock.Stop()
$exeBytes = (Get-Item $exePath).Length
if ($OneDir) {
    $totalBytes = (Get-ChildItem $onedirDir -Recurse -File | Measure-Object -Property Length -Sum).Sum
    Write-Host ("产物目录：{0}" -f $onedirDir)
    Write-Host ("启动 exe：{0}" -f $exePath)
    Write-Host ("体积：exe {0:N1} MB，整目录 {1:N1} MB（{2:N0} 字节）" -f `
        ($exeBytes / 1MB), ($totalBytes / 1MB), $totalBytes)
} else {
    $totalBytes = $exeBytes
    Write-Host ("产物：{0}" -f $exePath)
    Write-Host ("体积：{0:N1} MB（{1:N0} 字节）" -f ($exeBytes / 1MB), $exeBytes)
}
$hash = (Get-FileHash $exePath -Algorithm SHA256).Hash
Write-Host ("SHA256：{0}" -f $hash)
Write-Host ("耗时：{0:hh\:mm\:ss\.ff}" -f $clock.Elapsed)
exit 0
