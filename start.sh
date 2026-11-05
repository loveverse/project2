#!/usr/bin/env bash
# QD 短线工作台一键启动（Git Bash 版）
# 顺序：后端 API -> 等待就绪 -> Web 前端
# 不打开新窗口，日志写入 data/logs

set -u

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

BACKEND_URL='http://127.0.0.1:8000/api/health'
FRONTEND_URL='http://localhost:5173'
WEB_ROOT="$ROOT/web"
LOG_DIR="$ROOT/data/logs"
mkdir -p "$LOG_DIR"

BACKEND_OUT="$LOG_DIR/backend.log"
BACKEND_ERR="$LOG_DIR/backend.err.log"
FRONTEND_OUT="$LOG_DIR/frontend.log"
FRONTEND_ERR="$LOG_DIR/frontend.err.log"
BACKEND_PID_FILE="$LOG_DIR/backend.pid"
FRONTEND_PID_FILE="$LOG_DIR/frontend.pid"

if [ -t 1 ]; then
  C_CYAN=$'\033[0;36m'; C_GREEN=$'\033[0;32m'; C_RED=$'\033[0;31m'
  C_YELLOW=$'\033[0;33m'; C_GRAY=$'\033[0;90m'; C_NC=$'\033[0m'
else
  C_CYAN=''; C_GREEN=''; C_RED=''; C_YELLOW=''; C_GRAY=''; C_NC=''
fi

say()  { printf '%s\n' "$1"; }
ok()   { printf '%s%s%s\n' "$C_GREEN"  "$1" "$C_NC"; }
err()  { printf '%s%s%s\n' "$C_RED"    "$1" "$C_NC"; }
warn() { printf '%s%s%s\n' "$C_YELLOW" "$1" "$C_NC"; }
info() { printf '%s%s%s\n' "$C_CYAN"   "$1" "$C_NC"; }

test_url() {
  curl -fsS -o /dev/null --max-time "${2:-2}" "$1" >/dev/null 2>&1
}

wait_url() {
  local url="$1" seconds="${2:-60}" i
  for ((i = 0; i < seconds; i++)); do
    test_url "$url" 2 && return 0
    sleep 1
  done
  return 1
}

show_log_tail() {
  local path="$1" lines="${2:-12}"
  [ -f "$path" ] || return 0
  printf '%s--- %s ---%s\n' "$C_GRAY" "$path" "$C_NC"
  tail -n "$lines" "$path" 2>/dev/null
}

kill_tree() {
  local pid="$1"
  [ -n "$pid" ] || return 0
  kill -0 "$pid" 2>/dev/null || return 0
  taskkill //PID "$pid" //T //F >/dev/null 2>&1
}

BACKEND_PID=''
FRONTEND_PID=''
STARTED_BACKEND=0
STARTED_FRONTEND=0

cleanup() {
  trap - INT TERM EXIT
  if [ "$STARTED_FRONTEND" = 1 ]; then
    kill_tree "$FRONTEND_PID"
    rm -f "$FRONTEND_PID_FILE"
  fi
  if [ "$STARTED_BACKEND" = 1 ]; then
    kill_tree "$BACKEND_PID"
    rm -f "$BACKEND_PID_FILE"
  fi
  if [ "$STARTED_BACKEND" = 1 ] || [ "$STARTED_FRONTEND" = 1 ]; then
    warn '本次启动的进程已停止。'
  fi
}
trap cleanup INT TERM EXIT

main() {
  info '=========================================='
  info '  QD 短线工作台 一键启动'
  info '  后端 API -> 等待就绪 -> Web 前端'
  info '  不打开新窗口，日志写入 data/logs'
  info '=========================================='
  say ''

  say '[1/5] 检查运行环境'
  if ! command -v curl >/dev/null 2>&1; then
    err '[错误] 未找到 curl，请在 Git Bash 中运行本脚本'
    exit 1
  fi
  if ! command -v npm >/dev/null 2>&1; then
    err '[错误] 未找到 npm，请确认 Node.js 已安装'
    exit 1
  fi
  if [ ! -f "$ROOT/.venv/Scripts/qd.exe" ]; then
    err '[错误] 未找到 .venv/Scripts/qd.exe'
    say '请先安装后端依赖，例如：'
    say '  python -m venv .venv'
    say '  .venv/Scripts/pip install -e .'
    exit 1
  fi
  if [ ! -f "$WEB_ROOT/package.json" ]; then
    err '[错误] 未找到 web/package.json'
    exit 1
  fi
  if [ ! -d "$WEB_ROOT/node_modules" ]; then
    warn '[提示] 未找到 web/node_modules，正在安装前端依赖...'
    if ! npm --prefix "$WEB_ROOT" install; then
      err '[错误] npm install 失败'
      exit 1
    fi
  fi
  ok '[OK] 运行环境检查完成'
  say ''

  say '[2/5] 启动后端 API（如已运行则跳过）'
  if test_url "$BACKEND_URL" 2; then
    warn '[跳过] 后端 API 已在运行'
  else
    say '[启动] 后端 API: http://127.0.0.1:8000'
    "$ROOT/.venv/Scripts/qd.exe" serve --host 127.0.0.1 --port 8000 --scheduler >>"$BACKEND_OUT" 2>>"$BACKEND_ERR" &
    BACKEND_PID=$!
    printf '%s\n' "$BACKEND_PID" > "$BACKEND_PID_FILE"
    STARTED_BACKEND=1
  fi
  say ''

  say '[3/5] 等待后端 API 就绪...'
  if ! wait_url "$BACKEND_URL" 60; then
    err '[错误] 后端 API 60 秒内未就绪，日志如下：'
    show_log_tail "$BACKEND_ERR"
    show_log_tail "$BACKEND_OUT"
    exit 1
  fi
  ok '[OK] 后端 API 已就绪'
  say ''

  say '[4/5] 启动 Web 前端（如已运行则跳过）'
  if test_url "$FRONTEND_URL" 2; then
    warn '[跳过] Web 前端已在运行'
  else
    say '[启动] Web 前端: http://localhost:5173'
    npm --prefix "$WEB_ROOT" run dev >>"$FRONTEND_OUT" 2>>"$FRONTEND_ERR" &
    FRONTEND_PID=$!
    printf '%s\n' "$FRONTEND_PID" > "$FRONTEND_PID_FILE"
    STARTED_FRONTEND=1
  fi
  say ''

  say '[5/5] 等待 Web 前端就绪...'
  if ! wait_url "$FRONTEND_URL" 90; then
    err '[错误] Web 前端 90 秒内未就绪，日志如下：'
    show_log_tail "$FRONTEND_ERR"
    show_log_tail "$FRONTEND_OUT"
    exit 1
  fi
  ok '[OK] Web 前端已就绪'
  say ''

  info '=========================================='
  ok   '  启动完成'
  say  '  后端文档: http://127.0.0.1:8000/docs'
  say  '  前端页面: http://localhost:5173'
  say  '  后端日志: data/logs/backend.log / backend.err.log'
  say  '  前端日志: data/logs/frontend.log / frontend.err.log'
  info '=========================================='
  say ''

  if [ "$STARTED_BACKEND" = 0 ] && [ "$STARTED_FRONTEND" = 0 ]; then
    warn '两项服务均已在运行，本次未启动新进程。'
    exit 0
  fi

  info '服务运行中，按 Ctrl+C 停止本次启动的进程...'
  while true; do
    if [ "$STARTED_BACKEND" = 1 ] && ! kill -0 "$BACKEND_PID" 2>/dev/null; then
      err '[警告] 后端 API 进程已退出'
      show_log_tail "$BACKEND_ERR"
      exit 1
    fi
    if [ "$STARTED_FRONTEND" = 1 ] && ! kill -0 "$FRONTEND_PID" 2>/dev/null; then
      err '[警告] Web 前端进程已退出'
      show_log_tail "$FRONTEND_ERR"
      exit 1
    fi
    sleep 2
  done
}

main "$@"
