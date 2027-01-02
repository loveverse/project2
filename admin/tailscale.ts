import { execFile } from 'node:child_process'
import { existsSync, readFileSync } from 'node:fs'
import { isIPv4, type Socket } from 'node:net'
import { resolve } from 'node:path'
import { promisify } from 'node:util'
import { preview, type Connect, type Plugin } from 'vite'

const run = promisify(execFile)
const cli = async (...args: string[]) =>
  (await run('tailscale', args, { timeout: 5000 })).stdout.trim()

// 只信任 TCP 对端。IP 被重新分配时，新设备的 StableID 必须重新授权。
export function deviceGuard(host: string, port: number, devices: Record<string, string>): Connect.NextHandleFunction {
  const authority = `${host}:${port}`
  const connections = new WeakMap<Socket, Promise<boolean>>()
  async function allowed(ip: string) {
    if (ip === host) return true
    const id = devices[ip]
    if (typeof id !== 'string' || !id) return false
    const { Node } = JSON.parse(await cli('whois', '--json', ip))
    return Node.StableID === id && Node.Addresses.includes(`${ip}/32`)
  }
  return (req, res, next) => {
    const { host, origin } = req.headers
    const deny = () => {
      res.statusCode = 403
      res.end('Forbidden')
    }
    if (host !== authority || (origin !== undefined && origin !== `http://${authority}`)) return deny()
    const socket = req.socket
    if (!connections.has(socket)) connections.set(socket, allowed(socket.remoteAddress ?? ''))
    connections.get(socket)!.then(ok => ok ? next() : deny(), deny)
  }
}

// 开发服务继续监听回环地址。单独的预览服务只提供构建产物和同源 API。
export function tailscalePreview(): Plugin {
  return {
    name: 'qd-tailscale-preview',
    configureServer({ httpServer, config }) {
      const file = resolve(config.root, '../.dev/tailscale.json')
      if (!httpServer || !existsSync(file)) return
      httpServer.once('listening', async () => {
        try {
          const address = httpServer.address()
          if (!address || typeof address === 'string') return
          const { port } = address
          const devices = JSON.parse(readFileSync(file, 'utf8'))
          const host = await cli('ip', '-4')
          if (!isIPv4(host) || !/^100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\./.test(host)) {
            throw new Error('未获取到 Tailscale IPv4 地址')
          }
          if (!existsSync(resolve(config.root, 'dist/index.html'))) throw new Error('请先运行 pnpm run build')
          const site = await preview({
            configFile: false,
            root: config.root,
            preview: { host, port, strictPort: true, cors: false, proxy: config.server.proxy },
            plugins: [{
              name: 'qd-tailscale-devices',
              configurePreviewServer(server) {
                server.middlewares.use(deviceGuard(host, port, devices))
              }
            }]
          })
          if (!httpServer.listening) return site.close()
          httpServer.once('close', () => site.close())
          config.logger.info(`Tailscale 工作台 http://${host}:${port}/#/stocks`)
        } catch (error) {
          config.logger.warn(`Tailscale 工作台未启动：${error}`)
        }
      })
    }
  }
}
