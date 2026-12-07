import assert from 'node:assert/strict'
import { test } from 'node:test'
import pg from 'pg'
import { PostgresCredentialRegistry } from './identity.js'

const url = process.env.TEST_DATABASE_URL

test('Agent Profile reads its registry and current configuration from PostgreSQL', { skip: !url }, async () => {
  const pool = new pg.Pool({ connectionString: url })
  try {
    const registry = new PostgresCredentialRegistry(pool)
    assert.equal(await registry.authenticate('Bearer first'), null)
    const second = await registry.authenticate('Bearer second')
    assert.equal(second?.appId, 'b')
    assert.equal(second?.config.max_jobs, 1)
    const rotated = await registry.authenticate('Bearer rotated')
    assert.equal(rotated?.appId, 'a')
    assert.equal(rotated?.configRevision, 2)
    assert.equal(rotated?.config.memory_mode, 'off')
    assert.ok(rotated?.tenants.has('studio'))
  } finally {
    await pool.end()
  }
})
