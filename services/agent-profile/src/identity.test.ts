import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { test } from 'node:test'
import type { Pool } from 'pg'
import { permits, PostgresCredentialRegistry } from './identity.js'

test('queries a digest and applies permission and tenant checks', async () => {
  const pool = { query: async (_sql: string, values: Buffer[]) => {
    assert.deepEqual(values[0], createHash('sha256').update('test-token').digest())
    return { rows: [{ app_id: 'a', principal: 'backend', permissions: ['persona.read'],
      tenants: ['studio'], config_revision: '2', config: { mode: 'a' } }] }
  }} as unknown as Pool
  const registry = new PostgresCredentialRegistry(pool)
  assert.equal(await registry.authenticate('basic test-token'), null)
  assert.equal(await registry.authenticate('Bearer test-token with spaces'), null)
  const identity = await registry.authenticate('Bearer test-token')
  assert.ok(identity)
  assert.equal(identity.configRevision, 2)
  assert.ok(permits(identity, 'studio', 'persona.read'))
  assert.equal(permits(identity, 'other', 'persona.read'), false)
  assert.equal(permits(identity, 'studio', 'persona.write'), false)
})

test('unknown or revoked token is rejected', async () => {
  const pool = { query: async () => ({ rows: [] }) } as unknown as Pool
  assert.equal(await new PostgresCredentialRegistry(pool).authenticate('Bearer old'), null)
})
