import { execFileSync, spawn, spawnSync } from 'node:child_process'
import { existsSync } from 'node:fs'
import { createServer } from 'node:net'
import { join } from 'node:path'
import { setTimeout as sleep } from 'node:timers/promises'
import { parseArgs } from 'node:util'

const root = import.meta.dirname
const args = process.argv.slice(2).filter(arg => arg !== '--')
if (process.platform === 'win32') {
  const result = spawnSync('pwsh', ['-NoProfile', '-File', join(root, 'dev.ps1'), ...args], { stdio: 'inherit' })
  if (result.error) console.error(result.error.message)
  process.exit(result.status ?? 1)
}

const host = '127.0.0.1'
const qd = join(root, 'server/.venv/bin/qd')
const vite = join(root, 'admin/node_modules/vite/bin/vite.js')
const children = new Set()
let stopping = false

function port(value) {
  if (!/^\d+$/.test(value) || +value < 1 || +value > 65535) throw new Error(`无效端口 ${value}`)
  return String(+value)
}

function checkPort(port) {
  return new Promise((resolve, reject) => {
    const probe = createServer()
    probe.on('error', reject)
    probe.listen(Number(port), host, () => probe.close(resolve))
  })
}

// 仅匹配本仓库启动的独立进程组。即使启动器已异常退出，也无需依赖可能过期的 PID 文件。
function serviceGroups() {
  const rows = execFileSync('ps', ['-axww', '-o', 'pid=,pgid=,command='], {
    encoding: 'utf8', maxBuffer: 16 * 1024 * 1024
  })
  const groups = []
  for (const row of rows.split('\n')) {
    const match = row.match(/^\s*(\d+)\s+(\d+)\s+(.+)$/)
    if (!match || match[1] !== match[2]) continue
    const args = match[3].match(/^(.*) --port (\d+)$/)
    if (!args) continue
    const [, command, port] = args
    const pid = Number(match[1])
    if (command.endsWith(` ${qd} serve --scheduler --host ${host}`)) {
      groups.push({ pid, port, role: 'backend' })
    } else if (command.endsWith(` ${vite} --strictPort --host ${host}`)) {
      groups.push({ pid, port, role: 'frontend' })
    }
  }
  return groups
}

async function needsStart(role, port) {
  try {
    await checkPort(port)
    return true
  } catch (err) {
    if (err.code !== 'EADDRINUSE') throw err
  }
  const backend = role === 'backend'
  const label = backend ? '后端' : '前端'
  const service = serviceGroups().find(group => group.role === role && group.port === port)
  if (!service) {
    const flag = backend ? '-BackendPort' : '-AdminPort'
    throw new Error(`${label}端口 ${port} 已被其他进程占用，请用 ${flag} 指定其他端口。`)
  }
  const url = `http://${host}:${port}`
  try {
    const response = await fetch(url + (backend ? '/api/health' : '/'), {
      signal: AbortSignal.timeout(5000), redirect: 'error'
    })
    const healthy = backend ? (await response.json()).ok : (await response.text()).includes('/@vite/client')
    if (response.ok && healthy) {
      console.log(`${label}已在运行（PID ${service.pid}） ${url}${backend ? '/docs' : '/#/stocks'}`)
      return false
    }
  } catch {
    // 监听端口不代表服务已经就绪，不能在此时启动第二份实例。
  }
  throw new Error(`本项目${label}已占用端口 ${port}，但健康检查未通过，请稍后重试或检查日志。`)
}

function signalGroup(pid, signal) {
  try {
    process.kill(-pid, signal)
  } catch (err) {
    if (err.code !== 'ESRCH') throw err
  }
}

async function stopServices() {
  const groups = serviceGroups().map(group => group.pid)
  if (!groups.length) return console.log('未发现本项目的开发服务。')
  for (const pid of groups) signalGroup(pid, 'SIGTERM')
  for (let i = 0; i < 50; i++) {
    await sleep(200)
    if (!groups.some(pid => {
      try { process.kill(-pid, 0); return true } catch { return false }
    })) return console.log('本地开发服务已停止。')
  }
  throw new Error('服务尚未退出，请检查运行中的后台任务。')
}

function shutdown() {
  if (stopping) return
  stopping = true
  for (const child of children) signalGroup(child.pid, 'SIGTERM')
  // 后台抓取可能阻塞 Python 退出，给服务留出正常关闭的时间。
  setTimeout(() => {
    for (const child of children) signalGroup(child.pid, 'SIGKILL')
  }, 8000).unref()
}

function launch(command, args, cwd, env) {
  const child = spawn(command, args, {
    cwd: join(root, cwd), env: { ...process.env, ...env },
    stdio: ['ignore', 'inherit', 'inherit'], detached: true
  })
  if (child.pid) children.add(child)
  child.on('error', err => {
    console.error(err.message)
    process.exitCode = 1
    shutdown()
  })
  child.on('exit', (code, signal) => {
    children.delete(child)
    // Vite 收到 SIGTERM 后会主动以 128 + 15 退出。
    if (!stopping && code !== 0 && code !== 143 && signal !== 'SIGTERM') process.exitCode = 1
    shutdown()
  })
}

async function waitForBackend(url) {
  const deadline = Date.now() + 60000
  while (!stopping && Date.now() < deadline) {
    try {
      const response = await fetch(url + '/api/health', { signal: AbortSignal.timeout(2000) })
      if (response.ok && (await response.json()).ok) return
    } catch {
      // 首次导入依赖和初始化 DuckDB 期间，接口可能尚未开始监听。
    }
    await sleep(300)
  }
  if (!stopping) throw new Error('后端 API 60 秒内未就绪，请检查上方日志。')
}

async function main() {
  const { values } = parseArgs({
    args: args.map(arg => arg.replace(/^-(?=[A-Z])/, '--')),
    options: {
      Stop: { type: 'boolean' }, SkipStartupSync: { type: 'boolean' },
      BackendOnly: { type: 'boolean' }, FrontendOnly: { type: 'boolean' },
      BackendPort: { type: 'string', default: '8000' }, AdminPort: { type: 'string', default: '5173' }
    }
  })
  if (values.Stop) return stopServices()
  const backend = !values.FrontendOnly
  const frontend = !values.BackendOnly
  const apiPort = port(values.BackendPort)
  const adminPort = port(values.AdminPort)
  if (!backend && !frontend) throw new Error('BackendOnly 和 FrontendOnly 不能同时使用。')
  if (apiPort === adminPort) throw new Error('前后端端口不能相同。')
  if (backend && !existsSync(qd)) throw new Error('请按 README 初始化 server/.venv 并安装后端。')
  if (frontend && !existsSync(vite)) throw new Error('请先运行 pnpm install --frozen-lockfile。')
  const startBackend = backend && await needsStart('backend', apiPort)
  const startFrontend = frontend && await needsStart('frontend', adminPort)
  if (!startBackend && !startFrontend) return

  for (const signal of ['SIGINT', 'SIGTERM', 'SIGHUP']) process.on(signal, shutdown)
  if (startBackend) {
    const url = `http://${host}:${apiPort}`
    console.log(`启动后端 ${url}/docs`)
    launch(qd, ['serve', '--scheduler', '--host', host, '--port', apiPort], 'server',
      values.SkipStartupSync ? { QD_STARTUP_SYNC: '0' } : {})
    if (frontend) await waitForBackend(url)
  }
  if (startFrontend && !stopping) {
    launch(process.execPath, [vite, '--strictPort', '--host', host, '--port', adminPort],
      'admin', { QD_BACKEND_PORT: apiPort })
  }
}

main().catch(err => {
  console.error(err.message)
  process.exitCode = 1
  shutdown()
})
