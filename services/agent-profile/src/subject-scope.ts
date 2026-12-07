import type { Pool } from 'pg'
import type { Identity } from './identity.js'

/** A missing or ambiguous subject is deliberately indistinguishable. */
export async function resolveSubject(pool: Pool, identity: Identity, userId: string, permission: string): Promise<string | null> {
  if (!identity.permissions.has(permission) || identity.tenants.size === 0) return null
  const result = await pool.query<{tenant_id: string}>(`
    SELECT tenant_id FROM service_subject_grants
    WHERE app_id=$1 AND tenant_id = ANY($2::text[]) AND principal=$3 AND user_id=$4
    ORDER BY tenant_id LIMIT 2
  `, [identity.appId, [...identity.tenants], identity.principal, userId])
  return result.rows.length === 1 ? result.rows[0]?.tenant_id ?? null : null
}
