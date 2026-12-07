import assert from 'node:assert/strict'
import { test } from 'node:test'
import pg from 'pg'
import { PostgresCredentialRegistry } from './identity.js'
import { resolveSubject } from './subject-scope.js'

const url = process.env.TEST_AGENT_DATABASE_URL
test('subject access respects application, principal, permissions and tenant ambiguity', {skip: !url}, async () => {
  const pool = new pg.Pool({connectionString: url})
  try {
    const registry = new PostgresCredentialRegistry(pool)
    const a = await registry.authenticate('Bearer first')
    const b = await registry.authenticate('Bearer second')
    assert.ok(a && b)
    assert.equal(await resolveSubject(pool, a, 'u7', 'profile.manage'), null)
    assert.equal(await resolveSubject(pool, b, 'u7', 'profile.manage'), 'studio')
    assert.equal(await resolveSubject(pool, b, 'other', 'profile.manage'), null)
    assert.equal(await resolveSubject(pool, b, 'u7', 'profile.read'), null)
    assert.equal(await resolveSubject(pool, {...b, principal: 'unknown'}, 'u7', 'profile.manage'), null)
  } finally { await pool.end() }
})
