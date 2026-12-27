# Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot

# 对原生命令做 stderr 重定向必须先把 ErrorActionPreference 降到 Continue：
# 本文件顶部是 'Stop'，而 PS 5.1 在 Stop 下会把原生命令 stderr 的每一行包成
# ErrorRecord 抛出 NativeCommandError —— 脚本级终止，轮不到读 $LASTEXITCODE。
function Invoke-NativeCapturePS([string]$Exe, [string[]]$Arguments) {
    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $out = (& $Exe @Arguments 2>&1 | Out-String)
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prev
    }
    return [pscustomobject]@{ Ok = ($code -eq 0); Output = $out; Code = $code }
}

# 端口使用与 Unix 相同的项目解析器。
function Get-EaselPython {
    # 优先用项目内 venv：gateway.ps1 可能被 easel CLI 以外的方式调起，此时 PATH 上
    # 未必有正确的 python。回退链与 agents/sync.sh 一致。
    $venv = Join-Path $Root '.venv\Scripts\python.exe'
    if (Test-Path $venv) { return @($venv, @()) }
    $py = (Get-Command python -ErrorAction SilentlyContinue).Source
    if ($py) { return @($py, @()) }
    $pyLauncher = (Get-Command py -ErrorAction SilentlyContinue).Source
    if ($pyLauncher) { return @($pyLauncher, @('-3')) }
    return @($null, @())
}

$pyExe, $pyPre = Get-EaselPython
if (-not $pyExe) {
    Write-Error '[easel] 找不到 Python，无法解析 gateway 端口；请先运行 setup.ps1。'
    exit 1
}
# PS 5.1 按 [Console]::OutputEncoding 解码原生命令 stdout（中文系统是 OEM 936），
# 而 Python 输出 UTF-8；这里只取一个数字，仍统一设好编码以免将来扩展时踩坑。
$prevEnc = [Console]::OutputEncoding
$prevPyPath = $env:PYTHONPATH
try {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    $env:PYTHONPATH = $Root
    $probe = Invoke-NativeCapturePS $pyExe ($pyPre + @('-B', '-c',
        'from easel.gateway_endpoint import resolve_gateway_port as p; print(p())'))
} finally {
    [Console]::OutputEncoding = $prevEnc
    $env:PYTHONPATH = $prevPyPath
}
$Port = 0
if ($probe.Ok) { [void][int]::TryParse(($probe.Output -split "`n" | Where-Object { $_ } | Select-Object -Last 1).Trim(), [ref]$Port) }
# 解析不出来就明着失败，而不是退到一个猜的端口 —— 「悄悄探错端口」正是要根治的病。
if ($Port -le 0) {
    Write-Error "[easel] 无法解析 gateway 端口（需要能 import easel）。手动查：`n" +
                "        `$env:PYTHONPATH='$Root'; $pyExe -c ""from easel.gateway_endpoint import describe; print(describe())"""
    exit 1
}
$env:OPENCLAW_GATEWAY_PORT = "$Port"
$action = if ($args.Count -gt 0) { $args[0] } else { 'status' }
if ($action -notin @('start','stop','restart','status','logs')) {
    Write-Error 'Usage: gateway.ps1 {start|stop|restart|status|logs}'
    exit 1
}
$prevPyPath = $env:PYTHONPATH
Push-Location -LiteralPath $Root
try {
    $env:PYTHONPATH = $Root
    if ($action -eq 'logs') {
        $logPath = & $pyExe @pyPre -B -m easel.compat_service gateway log-path $Port
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        Get-Content -LiteralPath $logPath -Wait
    } else {
        & $pyExe @pyPre -B -m easel.compat_service gateway $action $Port
        exit $LASTEXITCODE
    }
} finally {
    Pop-Location
    $env:PYTHONPATH = $prevPyPath
}
