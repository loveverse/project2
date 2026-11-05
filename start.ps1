param()

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location -LiteralPath $Root

$backendUrl = 'http://127.0.0.1:8000/api/health'
$frontendUrl = 'http://localhost:5173'
$webRoot = Join-Path $Root 'web'
$logDir = Join-Path $Root 'data\logs'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null

$backendOut = Join-Path $logDir 'backend.log'
$backendErr = Join-Path $logDir 'backend.err.log'
$frontendOut = Join-Path $logDir 'frontend.log'
$frontendErr = Join-Path $logDir 'frontend.err.log'
$backendPidFile = Join-Path $logDir 'backend.pid'
$frontendPidFile = Join-Path $logDir 'frontend.pid'

function Test-Url {
    param([string]$Url, [int]$TimeoutSec = 2)
    try {
        $resp = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec $TimeoutSec
        return ($resp.StatusCode -ge 200 -and $resp.StatusCode -lt 400)
    } catch {
        return $false
    }
}

function Wait-Url {
    param([string]$Url, [int]$Seconds = 60)
    for ($i = 0; $i -lt $Seconds; $i++) {
        if (Test-Url -Url $Url -TimeoutSec 2) { return $true }
        Start-Sleep -Seconds 1
    }
    return $false
}

function Show-LogTail {
    param([string]$Path, [int]$Lines = 12)
    if (-not (Test-Path -LiteralPath $Path)) { return }
    Write-Host "--- $Path ---" -ForegroundColor DarkGray
    Get-Content -LiteralPath $Path -Tail $Lines -ErrorAction SilentlyContinue | ForEach-Object {
        Write-Host $_
    }
}

Write-Host '==========================================' -ForegroundColor Cyan
Write-Host '  QD 短线工作台 一键启动' -ForegroundColor Cyan
Write-Host '  后端 API -> 等待就绪 -> Web 前端' -ForegroundColor Cyan
Write-Host '  不打开新窗口，日志写入 data\logs' -ForegroundColor Cyan
Write-Host '==========================================' -ForegroundColor Cyan
Write-Host ''

Write-Host '[1/5] 检查运行环境'
if (-not (Test-Path (Join-Path $Root '.venv\Scripts\qd.exe'))) {
    Write-Host '[错误] 未找到 .venv\Scripts\qd.exe' -ForegroundColor Red
    Write-Host '请先安装后端依赖，例如：'
    Write-Host '  python -m venv .venv'
    Write-Host '  .venv\Scripts\pip install -e .'
    exit 1
}
if (-not (Test-Path (Join-Path $webRoot 'package.json'))) {
    Write-Host '[错误] 未找到 web\package.json' -ForegroundColor Red
    exit 1
}
if (-not (Test-Path (Join-Path $webRoot 'node_modules'))) {
    Write-Host '[提示] 未找到 web\node_modules，正在安装前端依赖...' -ForegroundColor Yellow
    Push-Location -LiteralPath $webRoot
    npm install
    $installCode = $LASTEXITCODE
    Pop-Location
    if ($installCode -ne 0) {
        Write-Host '[错误] npm install 失败' -ForegroundColor Red
        exit 1
    }
}
Write-Host '[OK] 运行环境检查完成' -ForegroundColor Green
Write-Host ''

$backendProc = $null
$frontendProc = $null
$startedBackend = $false
$startedFrontend = $false

try {
    Write-Host '[2/5] 启动后端 API（如已运行则跳过）'
    if (Test-Url -Url $backendUrl -TimeoutSec 2) {
        Write-Host '[跳过] 后端 API 已在运行' -ForegroundColor Yellow
    } else {
        Write-Host '[启动] 后端 API: http://127.0.0.1:8000'
        $backendProc = Start-Process -FilePath (Join-Path $Root '.venv\Scripts\qd.exe') `
            -ArgumentList @('serve', '--host', '127.0.0.1', '--port', '8000', '--scheduler') `
            -WorkingDirectory $Root -NoNewWindow -PassThru `
            -RedirectStandardOutput $backendOut -RedirectStandardError $backendErr
        Set-Content -LiteralPath $backendPidFile -Value $backendProc.Id -Encoding ascii
        $startedBackend = $true
    }
    Write-Host ''

    Write-Host '[3/5] 等待后端 API 就绪...'
    if (-not (Wait-Url -Url $backendUrl -Seconds 60)) {
        Write-Host '[错误] 后端 API 60 秒内未就绪，日志如下：' -ForegroundColor Red
        Show-LogTail -Path $backendErr
        Show-LogTail -Path $backendOut
        throw '后端 API 未就绪'
    }
    Write-Host '[OK] 后端 API 已就绪' -ForegroundColor Green
    Write-Host ''

    Write-Host '[4/5] 启动 Web 前端（如已运行则跳过）'
    if (Test-Url -Url $frontendUrl -TimeoutSec 2) {
        Write-Host '[跳过] Web 前端已在运行' -ForegroundColor Yellow
    } else {
        $npm = (Get-Command npm.cmd -ErrorAction SilentlyContinue).Source
        if (-not $npm) { throw '未找到 npm.cmd，请确认 Node.js 已安装' }
        Write-Host '[启动] Web 前端: http://localhost:5173'
        $frontendProc = Start-Process -FilePath $npm `
            -ArgumentList @('run', 'dev') `
            -WorkingDirectory $webRoot -NoNewWindow -PassThru `
            -RedirectStandardOutput $frontendOut -RedirectStandardError $frontendErr
        Set-Content -LiteralPath $frontendPidFile -Value $frontendProc.Id -Encoding ascii
        $startedFrontend = $true
    }
    Write-Host ''

    Write-Host '[5/5] 等待 Web 前端就绪...'
    if (-not (Wait-Url -Url $frontendUrl -Seconds 90)) {
        Write-Host '[错误] Web 前端 90 秒内未就绪，日志如下：' -ForegroundColor Red
        Show-LogTail -Path $frontendErr
        Show-LogTail -Path $frontendOut
        throw 'Web 前端未就绪'
    }
    Write-Host '[OK] Web 前端已就绪' -ForegroundColor Green
    Write-Host ''

    Write-Host '==========================================' -ForegroundColor Cyan
    Write-Host '  启动完成' -ForegroundColor Green
    Write-Host '  后端文档: http://127.0.0.1:8000/docs'
    Write-Host '  前端页面: http://localhost:5173'
    Write-Host '  后端日志: data\logs\backend.log / backend.err.log'
    Write-Host '  前端日志: data\logs\frontend.log / frontend.err.log'
    Write-Host '==========================================' -ForegroundColor Cyan
    Write-Host ''

    if (-not $startedBackend -and -not $startedFrontend) {
        Write-Host '两项服务均已在运行，本次未启动新进程。' -ForegroundColor Yellow
        return
    }

    Write-Host '服务运行中，按 Ctrl+C 停止本次启动的进程...' -ForegroundColor Cyan
    while ($true) {
        if ($startedBackend -and $backendProc.HasExited) {
            Write-Host '[警告] 后端 API 进程已退出' -ForegroundColor Red
            Show-LogTail -Path $backendErr
            break
        }
        if ($startedFrontend -and $frontendProc.HasExited) {
            Write-Host '[警告] Web 前端进程已退出' -ForegroundColor Red
            Show-LogTail -Path $frontendErr
            break
        }
        Start-Sleep -Seconds 2
    }
} catch {
    Write-Host "[错误] $($_.Exception.Message)" -ForegroundColor Red
} finally {
    if ($startedFrontend -and $frontendProc -and -not $frontendProc.HasExited) {
        & taskkill.exe /PID $frontendProc.Id /T /F | Out-Null
    }
    if ($startedBackend -and $backendProc -and -not $backendProc.HasExited) {
        & taskkill.exe /PID $backendProc.Id /T /F | Out-Null
    }
    if ($startedFrontend) {
        Remove-Item -LiteralPath $frontendPidFile -Force -ErrorAction SilentlyContinue
    }
    if ($startedBackend) {
        Remove-Item -LiteralPath $backendPidFile -Force -ErrorAction SilentlyContinue
    }
    if ($startedBackend -or $startedFrontend) {
        Write-Host '本次启动的进程已停止。' -ForegroundColor Yellow
    }
}
