#!/usr/bin/env bash
# QD 短线工作台一键停止（Git Bash 版）
# 停止顺序：Web 前端 -> 后端 API
# 复用 stop.ps1 的 PID 文件 + 端口检测逻辑，避免误杀其他进程。

set -u

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

PS_EXE=''
if command -v pwsh.exe >/dev/null 2>&1; then
  PS_EXE='pwsh.exe'
elif command -v powershell.exe >/dev/null 2>&1; then
  PS_EXE='powershell.exe'
fi

if [ -z "$PS_EXE" ]; then
  echo "[错误] 未找到 pwsh.exe 或 powershell.exe，请在 Windows Git Bash 中运行本脚本" >&2
  exit 1
fi

exec "$PS_EXE" -NoProfile -ExecutionPolicy Bypass -File "$ROOT/stop.ps1" "$@"
