[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [switch]$BackendOnly,
    [switch]$FrontendOnly
)

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location -LiteralPath $Root

$LogDir = Join-Path $Root 'data\logs'
$BackendPidFile = Join-Path $LogDir 'backend.pid'
$FrontendPidFile = Join-Path $LogDir 'frontend.pid'

function Write-Info([string]$Message) { Write-Host $Message -ForegroundColor Cyan }
function Write-Ok([string]$Message) { Write-Host $Message -ForegroundColor Green }
function Write-Warn([string]$Message) { Write-Host $Message -ForegroundColor Yellow }
function Write-Err([string]$Message) { Write-Host $Message -ForegroundColor Red }

$Backend = @{
    Name     = '后端 API'
    Port     = 8000
    PidFile  = $BackendPidFile
    Patterns = @('qd.exe', 'qd serve', 'qd.cli', 'qd.api')
}
$Frontend = @{
    Name     = 'Web 前端'
    Port     = 5173
    PidFile  = $FrontendPidFile
    Patterns = @('npm run dev', 'npm.cmd', 'web\node_modules', 'web/node_modules')
}

function Get-ProcessCommandLine([int]$ProcessId) {
    try {
        $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$ProcessId" -ErrorAction Stop
        return [string]$proc.CommandLine
    } catch {
        return ''
    }
}

function Test-OwnedProcess([int]$ProcessId, [string[]]$Patterns) {
    $cmd = Get-ProcessCommandLine $ProcessId
    if (-not $cmd) { return $false }
    $lower = $cmd.ToLowerInvariant()
    foreach ($pattern in $Patterns) {
        if ($lower.Contains($pattern.ToLowerInvariant())) { return $true }
    }
    return $false
}

function Get-PortOwners([int]$Port) {
    $owners = @()
    try {
        $connections = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction Stop
        $owners = @($connections | Select-Object -ExpandProperty OwningProcess -Unique)
    } catch {
        # 旧版 PowerShell 或权限不足时退回 netstat
        $lines = & netstat.exe -ano 2>$null | Select-String 'LISTENING'
        foreach ($line in $lines) {
            $text = ($line.ToString() -replace '\s+', ' ').Trim()
            $parts = $text.Split(' ')
            if ($parts.Length -ge 5 -and $parts[1] -match "[:.]$Port$") {
                $owners += [int]$parts[-1]
            }
        }
    }
    return @($owners | Where-Object { $_ -gt 0 } | Sort-Object -Unique)
}

function Stop-Tree([int]$ProcessId, [string]$Name) {
    $proc = Get-Process -Id $ProcessId -ErrorAction SilentlyContinue
    if (-not $proc) { return $false }

    if (-not $PSCmdlet.ShouldProcess("$Name (PID $ProcessId)", '停止进程树')) {
        return $true
    }

    & taskkill.exe /PID $ProcessId /T /F 2>$null | Out-Null
    if ($LASTEXITCODE -ne 0 -and (Get-Process -Id $ProcessId -ErrorAction SilentlyContinue)) {
        Stop-Process -Id $ProcessId -Force -ErrorAction SilentlyContinue
    }
    Start-Sleep -Milliseconds 500
    return -not [bool](Get-Process -Id $ProcessId -ErrorAction SilentlyContinue)
}

function Stop-Target($Target) {
    $stopped = $false

    # 1) 优先使用 start 脚本写入的 PID 文件，避免误杀端口上的其他程序
    if (Test-Path -LiteralPath $Target.PidFile) {
        $raw = Get-Content -LiteralPath $Target.PidFile -ErrorAction SilentlyContinue | Select-Object -First 1
        $pidValue = 0
        if ([int]::TryParse($raw.Trim(), [ref]$pidValue) -and $pidValue -gt 0) {
            if (Get-Process -Id $pidValue -ErrorAction SilentlyContinue) {
                if (Test-OwnedProcess $pidValue $Target.Patterns) {
                    Write-Info "通过 PID 文件停止 $($Target.Name)（PID $pidValue）..."
                    if (Stop-Tree $pidValue $Target.Name) { $stopped = $true }
                } else {
                    Write-Warn "PID $pidValue 不是预期的 $($Target.Name) 进程，忽略该 PID 文件"
                }
            }
        }
        Remove-Item -LiteralPath $Target.PidFile -Force -ErrorAction SilentlyContinue
    }

    # 2) 再按端口兜底，覆盖没有 PID 文件或 PID 文件过期的场景
    foreach ($owner in (Get-PortOwners $Target.Port)) {
        if (-not (Get-Process -Id $owner -ErrorAction SilentlyContinue)) { continue }
        if (-not (Test-OwnedProcess $owner $Target.Patterns)) {
            Write-Warn "端口 $($Target.Port) 被 PID $owner 占用，但不是 $($Target.Name)，已跳过"
            continue
        }
        Write-Info "停止 $($Target.Name)（端口 $($Target.Port)，PID $owner）..."
        if (Stop-Tree $owner $Target.Name) { $stopped = $true }
    }

    if (-not $stopped) {
        Write-Warn "$($Target.Name) 未发现运行中的进程"
    }
    return $stopped
}

if ($BackendOnly -and $FrontendOnly) {
    Write-Err '不能同时指定 -BackendOnly 和 -FrontendOnly'
    exit 1
}

Write-Host '==========================================' -ForegroundColor Cyan
Write-Host '  QD 短线工作台 一键停止' -ForegroundColor Cyan
Write-Host '  停止顺序：Web 前端 -> 后端 API' -ForegroundColor Cyan
Write-Host '==========================================' -ForegroundColor Cyan
Write-Host ''

$hadError = $false
$stoppedAny = $false

# 与启动顺序相反：先停前端，再停后端
if (-not $BackendOnly) {
    if (Stop-Target $Frontend) { $stoppedAny = $true }
}
if (-not $FrontendOnly) {
    if (Stop-Target $Backend) { $stoppedAny = $true }
}

if ($WhatIfPreference) {
    Write-Info '预览模式：未实际停止进程。'
    return
}

Start-Sleep -Seconds 1
if (-not $BackendOnly) {
    if (Get-PortOwners $Frontend.Port) {
        Write-Err "Web 前端端口 $($Frontend.Port) 仍被占用"
        $hadError = $true
    }
}
if (-not $FrontendOnly) {
    if (Get-PortOwners $Backend.Port) {
        Write-Err "后端 API 端口 $($Backend.Port) 仍被占用"
        $hadError = $true
    }
}

Write-Host ''
if ($hadError) {
    Write-Err '停止未完全成功，请查看上面的提示或手动结束对应进程。'
    exit 1
}
if ($stoppedAny) {
    Write-Ok '后端 API 与 Web 前端已停止。'
} else {
    Write-Warn '没有发现由一键启动脚本拉起的服务进程。'
}
exit 0
