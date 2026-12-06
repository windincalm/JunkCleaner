# 在桌面创建 / 修复 JunkCleaner 快捷方式（带自定义图标）
# 用法： powershell -ExecutionPolicy Bypass -File scripts\make_shortcut.ps1 [-Name "JunkCleaner 垃圾清理"]

param(
    [string]$Name = 'JunkCleaner 垃圾清理'
)

$ErrorActionPreference = 'Stop'

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$root = Split-Path -Parent $scriptDir
$app = Join-Path $root 'JunkCleaner.pyw'
$iconSrc = Join-Path $root 'assets\junkcleaner.ico'

if (-not (Test-Path $app)) { throw "找不到程序入口：$app" }

# 图标副本放 LocalAppData：实测本工作区路径下资源管理器解析 IconLocation 会失败
$iconDir = Join-Path $env:LOCALAPPDATA 'JunkCleaner'
New-Item -ItemType Directory -Path $iconDir -Force | Out-Null
$icon = Join-Path $iconDir 'junkcleaner.ico'
if (Test-Path $iconSrc) { Copy-Item $iconSrc $icon -Force }

$py = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $py) { throw '未找到 python' }
$pyw = Join-Path (Split-Path $py) 'pythonw.exe'
if (-not (Test-Path $pyw)) { $pyw = $py }

$desktop = [Environment]::GetFolderPath('Desktop')
$lnkPath = Join-Path $desktop ($Name + '.lnk')

$shell = New-Object -ComObject WScript.Shell
foreach ($target in @($lnkPath, (Join-Path "$env:APPDATA\Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar" ($Name + '.lnk')))) {
    if (-not $target) { continue }
    $sc = $shell.CreateShortcut($target)
    $sc.TargetPath = $pyw
    $sc.Arguments = '"' + $app + '"'
    $sc.WorkingDirectory = $root
    $sc.IconLocation = $icon + ',0'
    $sc.Description = 'JunkCleaner — 只读扫描、逐项勾选、默认可还原'
    $sc.WindowStyle = 1
    $sc.Save()
    Write-Host "已修复: $target"
}

try {
    $sig = '[DllImport("shell32.dll")] public static extern void SHChangeNotify(int e, int f, IntPtr a, IntPtr b);'
    Add-Type -MemberDefinition $sig -Name Shell32 -Namespace Win32 | Out-Null
    [Win32.Shell32]::SHChangeNotify(0x08000000, 0x0000, [IntPtr]::Zero, [IntPtr]::Zero)
} catch { }

Write-Host ''
Write-Host '完成。'
Write-Host ("  脚本： {0}" -f $app)
Write-Host ("  图标： {0}" -f $icon)
