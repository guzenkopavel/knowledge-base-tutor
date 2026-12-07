import { createHash } from 'node:crypto'
import { createServer, type ServerResponse } from 'node:http'
import { readFile, readdir } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import pg from 'pg'
import { PostgresCredentialRegistry } from './identity.js'
import { resolveSubject } from './subject-scope.js'
import { handlePersona } from './personas.js'
import { openPayloadStore } from './payload-store.js'

const databaseUrl = process.env.DATABASE_URL
const adapter = process.env.AGENT_PROFILE_ADAPTER ?? 'sql'
if (adapter !== 'sql' && adapter !== 'payload') throw new Error('invalid Agent Profile adapter')
const payload = adapter === 'payload' ? await openPayloadStore(databaseUrl, process.env.PAYLOAD_SECRET ?? '') : undefined
const port = Number(process.env.PORT ?? 8000)
if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error('invalid PORT')
const pool = new pg.Pool({ ...(databaseUrl ? {connectionString: databaseUrl} : {}), connectionTimeoutMillis: 5000 })
const registry = new PostgresCredentialRegistry(pool)
const root = fileURLToPath(new URL('../../../', import.meta.url))

async function ready(): Promise<boolean> {
  try {
    const owner = await pool.query<{role: string, db: string}>('SELECT current_user AS role, current_database() AS db')
    if (owner.rows[0]?.role !== 'companion_agent_profile' || owner.rows[0]?.db !== 'companion_agent_profile') return false
    const names = (await readdir(`${root}services/agent-profile/migrations`)).filter(n => n.endsWith('.sql')).sort()
    if (names.some(n => !/^[0-9]{4}_[a-z0-9_]+\.sql$/.test(n))) return false
    const files = [['common/0001_registry.sql', `${root}services/common/registry.sql`],
      ...names.map(n => [`agent-profile/${n}`, `${root}services/agent-profile/migrations/${n}`])]
    const wanted = new Map<string, string>()
    for (const [name, path] of files) {
      if (!name || !path) return false
      wanted.set(name, createHash('sha256').update(await readFile(path)).digest('hex'))
    }
    const actual = await pool.query<{name: string, digest: string}>('SELECT name,digest FROM schema_migrations')
    const unsupported = await pool.query<{present: boolean}>("SELECT EXISTS (SELECT 1 FROM agent_profile_app_adapters WHERE adapter='payload') AS present")
    return actual.rows.length === wanted.size && actual.rows.every(row => wanted.get(row.name) === row.digest)
      && (Boolean(payload) || !unsupported.rows[0]?.present)
  } catch { return false }
}
function send(res: ServerResponse, status: number, data: unknown, headers: Record<string, string> = {}) {
  res.writeHead(status, {'content-type': 'application/json', ...headers})
  res.end(JSON.stringify(data))
}
const server = createServer(async (req, res) => {
  try {
    if (req.method === 'GET' && req.url === '/health/live') return send(res, 200, {status: 'alive'})
    if (req.method === 'GET' && req.url === '/health/ready') {
      const status = await ready()
      return send(res, status ? 200 : 503, {status: status ? 'ready' : 'not_ready'})
    }
    if (req.method === 'GET' && req.url === '/_internal/auth-check') {
      const identity = await registry.authenticate(req.headers.authorization ?? '')
      if (!identity) return send(res, 401, {code: 'unauthenticated'}, {'www-authenticate': 'Bearer'})
      if (!identity.permissions.has('service.diagnostics')) return send(res, 403, {code: 'forbidden'})
      return send(res, 200, {app_id: identity.appId, principal: identity.principal,
        tenants: [...identity.tenants].sort(), config_revision: identity.configRevision})
    }
    const url = new URL(req.url ?? '/', 'http://service.invalid')
    if (await handlePersona(req, res, pool, url, payload)) return
    if (req.method === 'GET' && url.pathname === '/_internal/scope-check') {
      const identity = await registry.authenticate(req.headers.authorization ?? '')
      if (!identity) return send(res, 401, {code: 'unauthenticated'}, {'www-authenticate': 'Bearer'})
      if (!identity.permissions.has('service.diagnostics')) return send(res, 403, {code: 'forbidden'})
      const user = url.searchParams.get('user')
      if (!user) return send(res, 400, {code: 'invalid_request'})
      const tenant = await resolveSubject(pool, identity, user, 'service.diagnostics')
      if (!tenant) return send(res, 403, {code: 'forbidden'})
      return send(res, 200, {app_id: identity.appId, tenant, user, relation: null,
        memory_mode: identity.config.memory_mode ?? null, max_jobs: identity.config.max_jobs ?? null})
    }
    return send(res, 404, {code: 'not_found'})
  } catch { return send(res, 503, {code: 'unavailable'}) }
})
server.listen(port, '0.0.0.0')
for (const signal of ['SIGINT', 'SIGTERM'] as const) process.on(signal, () => {
  server.close(() => { void Promise.all([pool.end(), payload?.destroy()]).then(() => process.exit(0), () => process.exit(1)) })
})
