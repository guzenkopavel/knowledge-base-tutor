import { createHash } from 'node:crypto'
import type { Pool } from 'pg'

export type Identity = {
  appId: string
  principal: string
  tenants: ReadonlySet<string>
  permissions: ReadonlySet<string>
  configRevision: number
  config: Record<string, unknown>
}

/** Independent lookup against Agent Profile's own registry, on every request. */
export class PostgresCredentialRegistry {
  constructor(private readonly pool: Pool) {}

  async authenticate(authorization: string): Promise<Identity | null> {
    if (authorization.length > 8192) return null
    const match = /^Bearer ([^ ]+)$/i.exec(authorization)
    if (!match?.[1]) return null
    const digest = createHash('sha256').update(match[1], 'utf8').digest()
    const result = await this.pool.query<{
      app_id: string; principal: string; permissions: string[]; tenants: string[]
      config_revision: string | number; config: Record<string, unknown>
    }>(`
      SELECT c.app_id, c.principal, c.permissions,
             array_agg(t.tenant_id ORDER BY t.tenant_id) AS tenants,
             a.config_revision, a.config
      FROM credentials AS c
      JOIN applications AS a ON a.app_id = c.app_id
      JOIN credential_tenants AS t
        ON t.credential_digest = c.credential_digest AND t.app_id = c.app_id
      WHERE c.credential_digest = $1 AND c.revoked_at IS NULL
      GROUP BY c.app_id, c.principal, c.permissions, a.config_revision, a.config
    `, [digest])
    const row = result.rows[0]
    if (!row) return null
    return {
      appId: row.app_id, principal: row.principal,
      permissions: new Set(row.permissions), tenants: new Set(row.tenants),
      configRevision: Number(row.config_revision), config: row.config,
    }
  }
}

/** Call after authenticating; target-specific user/persona checks remain mandatory. */
export function permits(identity: Identity, tenant: string, permission: string): boolean {
  return identity.tenants.has(tenant) && identity.permissions.has(permission)
}
