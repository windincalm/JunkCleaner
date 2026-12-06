<#
  sync-to-install.ps1 —— 开发副本 -> 安装目录（%LOCALAPPDATA%\Programs\JunkCleaner）

  白名单同步，只搬这些，其余一律不碰：
    JunkCleaner.pyw、cli.py、README.md、启动.bat -> 安装根；scripts\make_icon.py -> 安装\scripts
    junkcleaner\** -> 安装\junkcleaner（剔除 __pycache__ / *.pyc / dev\ / web\_shots\ / web 根下的预览 PNG）；assets\** -> 安装\assets
  默认干跑：只读源与目标、只打印计划，不写盘、不跑 compileall、不删任何东西；-Force 才做语法检查、复制、SHA256 校验。
  -Force 唯一会删的是自己刚建的 GUID 临时目录；没有镜像模式、没有清理参数，安装目录里不存在删除路径。
  数据（journal.db、webui-error.log）在 %LOCALAPPDATA%\JunkCleaner\data，不在程序目录，不参与同步。
  用法：powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\sync-to-install.ps1 [-Force]
  退出码：0 成功 / 2 缺目录或源文件 / 3 语法检查失败 / 4 复制失败 / 5 哈希不一致
#>
param(
    [switch]$WhatIf,
    [switch]$Force,
    [string]$SourcePath  = (Split-Path -Parent $PSScriptRoot),
    [string]$InstallPath = (Join-Path $env:LOCALAPPDATA 'Programs\JunkCleaner'),
    [string]$PythonExe   = 'python'
)
$ErrorActionPreference = 'Stop'
$FileList    = @('JunkCleaner.pyw', 'cli.py', 'README.md', '启动.bat', 'scripts\make_icon.py')
$DirList     = @('junkcleaner', 'assets')
$ExcludeDirs = @('__pycache__', 'data', 'tests')
$ExcludeExt  = @('.pyc', '.pyo'); $ExcludeGlobs = @('^junkcleaner\\dev\\', '^junkcleaner\\web\\_shots\\', '^junkcleaner\\web\\[^\\]+\.png$')
$CodeOk, $CodeDir, $CodeSyntax, $CodeCopy, $CodeHash = 0, 2, 3, 4, 5
function Fail {
    param([string]$Message, [int]$Code)
    Write-Host ''
    Write-Host ('  [FAIL] ' + $Message) -ForegroundColor Red
    Write-Host ('  已中止，退出码 ' + $Code + '。') -ForegroundColor Red
    exit $Code
}
function Get-SyncPlan {
    param([string]$Src, [string]$Dst)
    $plan = New-Object System.Collections.ArrayList; $miss = New-Object System.Collections.ArrayList
    $spec = @($FileList | ForEach-Object { [pscustomobject]@{ Rel = $_; Dir = $false } }) + @($DirList | ForEach-Object { [pscustomobject]@{ Rel = $_; Dir = $true } })
    foreach ($it in $spec) {
        $sp = Join-Path $Src $it.Rel
        if (-not (Test-Path -LiteralPath $sp)) { [void]$miss.Add($it.Rel); continue }
        if (-not $it.Dir) {
            [void]$plan.Add([pscustomobject]@{ Rel = $it.Rel; Source = $sp; Dest = (Join-Path $Dst $it.Rel) })
            continue
        }
        foreach ($f in @(Get-ChildItem -LiteralPath $sp -Recurse -File -Force)) {
            $relPath = $it.Rel + '\' + $f.FullName.Substring($sp.Length).TrimStart('\')
            if (@($relPath -split '\\' | Where-Object { $ExcludeDirs -contains $_ }).Count -gt 0) { continue }
            if ($ExcludeExt -contains $f.Extension.ToLower()) { continue }
            if (@($ExcludeGlobs | Where-Object { $relPath -match $_ }).Count -gt 0) { continue }
            [void]$plan.Add([pscustomobject]@{ Rel = $relPath; Source = $f.FullName; Dest = (Join-Path $Dst $relPath) })
        }
    }
    [pscustomobject]@{ Files = @($plan); Missing = @($miss) }
}
# 语法检查：pyc 全写临时目录，源码树不留产物；删除只针对本次新建的那层临时目录
function Test-Syntax {
    param([string]$Src, [string]$Py)
    $cache = Join-Path $env:TEMP ('jc-syntax-' + [guid]::NewGuid().ToString('N'))
    $oldPyc = $env:PYTHONPYCACHEPREFIX; $oldEap = $ErrorActionPreference
    $out = @(); $code = 0
    $env:PYTHONPYCACHEPREFIX = $cache; $ErrorActionPreference = 'Continue'
    try {
        $out  = @(& $Py -m compileall -q -f (Join-Path $Src 'junkcleaner') (Join-Path $Src 'cli.py') 2>&1)
        $code = $LASTEXITCODE
        if ($code -eq 0) {
            $stmt = 'import py_compile,sys; py_compile.compile(sys.argv[1], doraise=True)'
            $out += @(& $Py -c $stmt (Join-Path $Src 'JunkCleaner.pyw') 2>&1)
            $code = $LASTEXITCODE
        }
    }
    finally {
        $ErrorActionPreference = $oldEap; $env:PYTHONPYCACHEPREFIX = $oldPyc
        if (Test-Path -LiteralPath $cache) { [System.IO.Directory]::Delete($cache, $true) }
    }
    [pscustomobject]@{ Code = [int]$code; Log = @($out | ForEach-Object { "$_" }) }
}
$isDryRun = -not $Force
if ($WhatIf) { $isDryRun = $true; if ($Force) { Write-Host '  -WhatIf 优先于 -Force，按干跑处理。' -ForegroundColor Yellow } }
Write-Host '  JunkCleaner : 开发副本 -> 安装目录 同步（白名单）' -ForegroundColor White
Write-Host ('  ' + ('-' * 64)) -ForegroundColor DarkGray
Write-Host ('  源目录   : ' + $SourcePath)
Write-Host ('  安装目录 : ' + $InstallPath)
Write-Host ('  模式     : ' + $(if ($isDryRun) { 'DRY-RUN（不写不删）' } else { 'EXECUTE（-Force，真正复制）' }))
if (-not (Test-Path -LiteralPath $SourcePath -PathType Container)) { Fail ('源目录不存在: ' + $SourcePath) $CodeDir }
if (-not (Test-Path -LiteralPath $InstallPath -PathType Container)) { Fail ('安装目录不存在: ' + $InstallPath) $CodeDir }
$srcFull = (Resolve-Path -LiteralPath $SourcePath).Path.TrimEnd('\')
$dstFull = (Resolve-Path -LiteralPath $InstallPath).Path.TrimEnd('\')
if ($srcFull -eq $dstFull) { Fail '源目录与安装目录相同，拒绝执行。' $CodeDir }
if ($srcFull.StartsWith($dstFull + '\', 'OrdinalIgnoreCase') -or $dstFull.StartsWith($srcFull + '\', 'OrdinalIgnoreCase')) { Fail '源目录与安装目录互相嵌套，拒绝执行。' $CodeDir }
Write-Host '  [OK]  目录检查：源与目标不同、互不嵌套' -ForegroundColor Green
$plan = Get-SyncPlan -Src $srcFull -Dst $dstFull
if ($plan.Missing.Count -gt 0) { Fail ('源端缺少: ' + ($plan.Missing -join ', ')) $CodeDir }
if (@($plan.Files | Where-Object { @($_.Rel -split '\\' | Where-Object { $_ -eq 'data' }).Count -gt 0 }).Count -gt 0) { Fail '计划里混进 data\，拒绝执行。' $CodeDir }
Write-Host ('  [OK]  白名单展开 ' + $plan.Files.Count + ' 个文件（无 __pycache__ / data / tests / dev / _shots / 预览图）') -ForegroundColor Green

if ($isDryRun) { Write-Host '  [1/4] 语法检查：干跑跳过（-Force 时才跑 compileall），本次不写盘' -ForegroundColor DarkGray }
else {
    Write-Host '  [1/4] 语法检查（python -m compileall，pyc 写临时目录）' -ForegroundColor Cyan
    if (-not (Get-Command $PythonExe -ErrorAction SilentlyContinue)) { Fail ('找不到 Python: ' + $PythonExe + '，语法检查无法进行。') $CodeSyntax }
    $syn = Test-Syntax -Src $srcFull -Py $PythonExe
    foreach ($l in $syn.Log) { Write-Host ('        ' + $l) -ForegroundColor DarkGray }
    if ($syn.Code -ne 0) { Fail ('语法检查未通过（退出码 ' + $syn.Code + '），坏代码不推送。') $CodeSyntax }
    Write-Host '  [OK]  语法检查通过' -ForegroundColor Green
}
$rows = @(foreach ($p in $plan.Files) {
    $action = 'new'; $why = '目标不存在'
    if (Test-Path -LiteralPath $p.Dest -PathType Leaf) {
        $hs = (Get-FileHash -LiteralPath $p.Source -Algorithm SHA256).Hash
        $hd = (Get-FileHash -LiteralPath $p.Dest -Algorithm SHA256).Hash
        if ($hs -eq $hd) { $action = 'same'; $why = 'SHA256 相同' } else { $action = 'update'; $why = 'SHA256 不同' }
    }
    [pscustomobject]@{ Rel = $p.Rel; Source = $p.Source; Dest = $p.Dest; Action = $action; Why = $why }
})
Write-Host '  [2/4] 同步计划（逐文件 SHA256 比对）' -ForegroundColor Cyan
foreach ($r in $rows) {
    $tag = '[不变]'; $color = 'DarkGray'
    if ($r.Action -eq 'new') { $tag = '[新增]'; $color = 'Green' }
    if ($r.Action -eq 'update') { $tag = '[覆盖]'; $color = 'Yellow' }
    Write-Host ('        ' + $tag + ' ' + $r.Rel) -ForegroundColor $color -NoNewline
    Write-Host ('   (' + $r.Why + ')') -ForegroundColor DarkGray
}
$newRows = @($rows | Where-Object { $_.Action -eq 'new' }); $updRows = @($rows | Where-Object { $_.Action -eq 'update' }); $sameRows = @($rows | Where-Object { $_.Action -eq 'same' })
$wanted = @{}; foreach ($r in $rows) { $wanted[$r.Dest.ToLowerInvariant()] = 1 }
$extra = @(Get-ChildItem -LiteralPath $dstFull -Recurse -File -Force | Where-Object { -not $wanted.ContainsKey($_.FullName.ToLowerInvariant()) })
Write-Host ('        新增 ' + $newRows.Count + ' / 覆盖 ' + $updRows.Count + ' / 不变 ' + $sameRows.Count + ' / 删除 0；安装目录 ' + $extra.Count + ' 个清单外文件保留不动') -ForegroundColor White
if ($isDryRun) {
    Write-Host ''
    Write-Host '  [3/4] DRY-RUN：未复制、未覆盖、未删除任何文件。' -ForegroundColor Green
    Write-Host '        确认后执行：powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\sync-to-install.ps1 -Force' -ForegroundColor DarkGray
    Write-Host '  [4/4] 结束，退出码 0。' -ForegroundColor Green
    exit $CodeOk
}
Write-Host '  [3/4] 复制（-Force）' -ForegroundColor Cyan
foreach ($r in @($rows | Where-Object { $_.Action -ne 'same' })) {
    $dir = Split-Path -Parent $r.Dest
    if (-not (Test-Path -LiteralPath $dir -PathType Container)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
    try { Copy-Item -LiteralPath $r.Source -Destination $r.Dest -Force }
    catch { Fail ('复制失败 ' + $r.Rel + '：' + $_.Exception.Message) $CodeCopy }
}
Write-Host ('  [OK]  已写入 ' + ($newRows.Count + $updRows.Count) + ' 个文件，未删除任何文件') -ForegroundColor Green
Write-Host '  [4/4] SHA256 逐个校验（源 vs 安装）' -ForegroundColor Cyan
$bad = @(foreach ($r in $rows) {
    if (-not (Test-Path -LiteralPath $r.Dest -PathType Leaf)) { $r.Rel + '   <- 目标文件缺失'; continue }
    $hs = (Get-FileHash -LiteralPath $r.Source -Algorithm SHA256).Hash
    $hd = (Get-FileHash -LiteralPath $r.Dest -Algorithm SHA256).Hash
    if ($hs -ne $hd) { $r.Rel + '   <- ' + $hs.Substring(0, 12) + ' != ' + $hd.Substring(0, 12) }
})
if ($bad.Count -gt 0) { foreach ($b in $bad) { Write-Host ('        ' + $b) -ForegroundColor Red }; Fail ('SHA256 不一致：' + $bad.Count + ' 个文件。') $CodeHash }
Write-Host ('  [OK]  ' + $rows.Count + ' 个文件逐字节一致') -ForegroundColor Green
Write-Host '  同步成功。' -ForegroundColor Green
exit $CodeOk
