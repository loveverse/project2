import { spawnSync } from 'node:child_process'
import { join } from 'node:path'

const server = join(import.meta.dirname, '..', 'server')
const python = join(server, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python')
const result = spawnSync(python, ['-m', ...process.argv.slice(2)], { cwd: server, stdio: 'inherit' })

if (result.error) {
  console.error(result.error.code === 'ENOENT'
    ? '找不到 server/.venv 的 Python，请按 README 创建虚拟环境并安装 server[dev]。'
    : result.error.message)
}
process.exitCode = result.status ?? 1
