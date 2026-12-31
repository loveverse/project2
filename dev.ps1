#Requires -Version 7.0
param(
  [int]$BackendPort = 8000,
  [int]$AdminPort = 5173,
  [switch]$BackendOnly,
  [switch]$FrontendOnly,
  [switch]$Stop,
  [switch]$SkipStartupSync
)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$devDir = Join-Path $root '.dev'
$pidFile = Join-Path $devDir 'pids.json'
$backendOut = Join-Path $devDir 'backend.log'
$backendErr = Join-Path $devDir 'backend.err.log'
$adminDir = Join-Path $root 'admin'
$serverDir = Join-Path $root 'server'
$qdExe = Join-Path $serverDir '.venv\Scripts\qd.exe'

function Get-PortOwner {
  param([int]$Port)
  try {
    return (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction Stop |
      Select-Object -First 1 -ExpandProperty OwningProcess)
  } catch {
    return $null
  }
}

function Stop-ProcessTree {
  param([int]$ProcessId)
  if ($ProcessId -and (Get-Process -Id $ProcessId -ErrorAction SilentlyContinue)) {
    & taskkill.exe /PID $ProcessId /T /F *> $null
  }
}

function Get-ProcessInfo {
  param([int]$ProcessId)
  try {
    return (Get-CimInstance Win32_Process -Filter "ProcessId=$ProcessId" -ErrorAction Stop)
  } catch {
    return $null
  }
}

# 判断进程是否源自本仓库（含其父进程链），避免误杀端口上的其它应用
function Test-RepoProcess {
  param($ProcessInfo)
  $depth = 0
  while ($ProcessInfo -and $depth -lt 4) {
    $exePath = $ProcessInfo.ExecutablePath
    $cmdLine = $ProcessInfo.CommandLine
    if ($exePath -and $exePath.StartsWith($root, [System.StringComparison]::OrdinalIgnoreCase)) { return $true }
    if ($cmdLine -and $cmdLine.IndexOf($root, [System.StringComparison]::OrdinalIgnoreCase) -ge 0) { return $true }
    if (-not $ProcessInfo.ParentProcessId) { break }
    $ProcessInfo = Get-ProcessInfo -ProcessId ([int]$ProcessInfo.ParentProcessId)
    $depth++
  }
  return $false
}

function Stop-PortOwners {
  $killed = @()
  foreach ($port in @($BackendPort, $AdminPort)) {
    $owner = Get-PortOwner -Port $port
    if (-not $owner) { continue }
    $info = Get-ProcessInfo -ProcessId ([int]$owner)
    if (Test-RepoProcess -ProcessInfo $info) {
      Stop-ProcessTree -ProcessId ([int]$owner)
      $killed += "端口 $port (PID $owner)"
    } else {
      $name = if ($info) { $info.Name } else { '未知进程' }
      Write-Host "端口 $port 被非本项目进程 PID $owner ($name) 占用，已跳过。" -ForegroundColor Yellow
    }
  }
  return $killed
}

function Test-BackendReady {
  try {
    $resp = Invoke-WebRequest -Uri "http://127.0.0.1:$BackendPort/api/health" -UseBasicParsing -TimeoutSec 2
    return ($resp.StatusCode -ge 200 -and $resp.StatusCode -lt 400)
  } catch {
    return $false
  }
}

function Wait-BackendReady {
  param([int]$Seconds = 60)
  for ($i = 0; $i -lt $Seconds; $i++) {
    if (Test-BackendReady) { return $true }
    Start-Sleep -Seconds 1
  }
  return $false
}

function Show-LogTail {
  param([string]$Path, [int]$Lines = 15)
  if (-not (Test-Path -LiteralPath $Path)) { return }
  Write-Host "--- $Path ---" -ForegroundColor DarkGray
  Get-Content -LiteralPath $Path -Tail $Lines -ErrorAction SilentlyContinue | ForEach-Object { Write-Host $_ }
}

function Stop-DevServices {
  $stopped = $false
  if (Test-Path $pidFile) {
    try {
      $saved = Get-Content $pidFile -Raw | ConvertFrom-Json
      foreach ($name in @('backend', 'admin')) {
        $procId = $saved.$name
        if ($procId) {
          Stop-ProcessTree -ProcessId ([int]$procId)
          if (-not (Get-Process -Id ([int]$procId) -ErrorAction SilentlyContinue)) { $stopped = $true }
        }
      }
    } catch { }
    Remove-Item $pidFile -ErrorAction SilentlyContinue
  }
  # pids.json 丢失或被覆盖时，端口上的残留进程仍需清理
  $killed = Stop-PortOwners
  if ($killed.Count -gt 0) {
    Write-Host "已释放：$($killed -join '、')" -ForegroundColor DarkGray
    $stopped = $true
  }
  if ($stopped) {
    Write-Host '本地开发服务已停止。' -ForegroundColor Green
  } else {
    Write-Host '未发现由 dev.ps1 拉起的服务进程。' -ForegroundColor Yellow
  }
}

if ($Stop) {
  Stop-DevServices
  exit 0
}

if (-not (Test-Path $qdExe)) {
  throw "未找到 $qdExe，请先执行：python -m venv server\.venv && server\.venv\Scripts\pip install -e server"
}
if (-not (Test-Path (Join-Path $adminDir 'package.json'))) {
  throw '未找到 admin\package.json。'
}

$pnpm = Get-Command pnpm.cmd -ErrorAction SilentlyContinue
if (-not $pnpm) { $pnpm = Get-Command pnpm -ErrorAction SilentlyContinue }
if (-not $pnpm) { throw '未找到 pnpm，请先安装 Node.js 22+ 与 pnpm。' }
if (-not (Test-Path (Join-Path $adminDir 'node_modules'))) {
  Write-Host '[提示] 未找到 admin\node_modules，正在安装前端依赖...' -ForegroundColor Yellow
  & $pnpm.Source install
  if ($LASTEXITCODE -ne 0) { throw 'pnpm install 失败。' }
}

New-Item -ItemType Directory -Force $devDir | Out-Null

if (-not $FrontendOnly) {
  $owner = Get-PortOwner -Port $BackendPort
  if ($owner) {
    $info = Get-ProcessInfo -ProcessId ([int]$owner)
    $ownerName = if ($info) { $info.Name } else { '未知进程' }
    throw "后端端口 $BackendPort 已被 PID $owner ($ownerName) 占用。请先执行 pnpm run dev:stop，或通过 -BackendPort 更换端口。"
  }
}

if (-not $FrontendOnly -and $BackendOnly) {
  Write-Host "启动后端: http://127.0.0.1:$BackendPort/api" -ForegroundColor Cyan
  Push-Location $serverDir
  try {
    # 只在拉起后端期间生效，启动后立即恢复，避免污染同一终端里的其它命令
    if ($SkipStartupSync) { $env:QD_STARTUP_SYNC = '0' }
    & $qdExe serve --host 127.0.0.1 --port $BackendPort --scheduler
  } finally {
    Remove-Item Env:QD_STARTUP_SYNC -ErrorAction SilentlyContinue
    Pop-Location
  }
  exit 0
}

$backendProc = $null

try {
  if (-not $FrontendOnly) {
    Write-Host "[1/3] 启动后端 API: http://127.0.0.1:$BackendPort" -ForegroundColor Cyan
    if ($SkipStartupSync) { $env:QD_STARTUP_SYNC = '0' }
    try {
      $backendProc = Start-Process -FilePath $qdExe `
        -ArgumentList @('serve', '--host', '127.0.0.1', '--port', "$BackendPort", '--scheduler') `
        -WorkingDirectory $serverDir -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput $backendOut -RedirectStandardError $backendErr
    } finally {
      # 子进程已继承环境变量，这里立即恢复，避免前端 dev 进程也带上
      Remove-Item Env:QD_STARTUP_SYNC -ErrorAction SilentlyContinue
    }
    Set-Content -Path $pidFile -Value (@{ backend = $backendProc.Id } | ConvertTo-Json)

    Write-Host '[2/3] 等待后端 API 就绪...' -ForegroundColor Cyan
    if (-not (Wait-BackendReady -Seconds 60)) {
      Write-Host '[错误] 后端 API 60 秒内未就绪，日志如下：' -ForegroundColor Red
      Show-LogTail -Path $backendErr
      Show-LogTail -Path $backendOut
      throw '后端 API 未就绪'
    }
    Write-Host '[OK] 后端 API 已就绪' -ForegroundColor Green
  }

  $adminUrl = "http://127.0.0.1:$AdminPort"
  Write-Host "[3/3] 启动管理前端: $adminUrl" -ForegroundColor Cyan
  Write-Host ''
  Write-Host '============================================================' -ForegroundColor Green
  Write-Host ' QD 短线工作台 · 本地开发环境' -ForegroundColor Green
  Write-Host '============================================================' -ForegroundColor Green
  Write-Host " 后端地址:   http://127.0.0.1:$BackendPort/api"
  Write-Host " 接口文档:   http://127.0.0.1:$BackendPort/docs"
  Write-Host " 前端地址:   $adminUrl"
  Write-Host " 后端日志:   .dev\backend.log / .dev\backend.err.log"
  Write-Host " 启动自检:   $(if ($SkipStartupSync) { '已跳过' } else { '开启' })"
  Write-Host ' 停止服务:   当前控制台按 Ctrl+C，或另开终端 pnpm run dev:stop'
  Write-Host '============================================================' -ForegroundColor Green
  Write-Host ''

  Push-Location $root
  try {
    & $pnpm.Source --filter '@qd/admin' dev
  } finally {
    Pop-Location
  }
} catch {
  Write-Host "[错误] $($_.Exception.Message)" -ForegroundColor Red
} finally {
  if ($backendProc -and -not $backendProc.HasExited) {
    Stop-ProcessTree -ProcessId $backendProc.Id
  }
  Remove-Item $pidFile -ErrorAction SilentlyContinue
}
