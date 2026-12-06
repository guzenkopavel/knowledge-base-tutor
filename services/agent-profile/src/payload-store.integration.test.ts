import assert from 'node:assert/strict'
import {test} from 'node:test'
import {readFile} from 'node:fs/promises'
import pg from 'pg'
import {sql} from '@payloadcms/db-postgres/drizzle'
import {openPayloadStore, readPublication, readVariant, writePublication, writeVariant} from './payload-store.js'
import {withPayloadTransaction} from './payload-transaction.js'

const dsn = process.env.TEST_PAYLOAD_DATABASE_URL

test('Payload enforces delegated scope and shares atomic transactions with control tables', {skip: !dsn}, async () => {
  const pool = new pg.Pool({connectionString: dsn})
  const migrated = process.env.PAYLOAD_TEST_MIGRATED === '1'
  if (migrated) await pool.query(await readFile(new URL('../migrations/0004_payload_schema.sql', import.meta.url), 'utf8'))
  else await pool.query('CREATE SCHEMA IF NOT EXISTS agent_payload')
  await pool.query('CREATE TABLE payload_tx_probe (id text PRIMARY KEY)')
  await pool.query('CREATE TABLE agent_payload_commit_receipts (receipt_id uuid PRIMARY KEY, created_at timestamptz DEFAULT clock_timestamp())')
  const payload = await openPayloadStore(dsn!, 'disposable-test-secret-not-for-production', !migrated)
  const owner = {id: 'backend', collection: 'users', app: 'a', tenant: 't', user: 'u1', principal: 'backend'}
  const other = {...owner, user: 'u2'}
  const foreign = {...owner, app: 'b'}
  const read = (user: any) => ({user, overrideAccess: false as const, depth: 0})
  try {
    const transactionID = await payload.db.beginTransaction()
    assert.ok(transactionID)
    const session = payload.db.sessions?.[transactionID]
    assert.ok(session)
    await (session.db as any).execute(sql`INSERT INTO public.payload_tx_probe(id) VALUES ('rolled-back')`)
    await payload.create({collection: 'persona-cards', data: {app: 'a', tenant: 't', persona: 'mira',
      author: 'u1', visibility: 'private', revision: 1, card: {name: 'Mira'}},
      req: {transactionID}, ...read(owner)})
    await payload.db.rollbackTransaction(transactionID)
    assert.equal((await pool.query('SELECT count(*)::int AS n FROM payload_tx_probe')).rows[0].n, 0)
    assert.equal((await payload.find({collection: 'persona-cards', ...read(owner)})).totalDocs, 0)

    const committed = await payload.db.beginTransaction()
    assert.ok(committed)
    const session2 = payload.db.sessions?.[committed]
    assert.ok(session2)
    await (session2.db as any).execute(sql`INSERT INTO public.payload_tx_probe(id) VALUES ('committed')`)
    await payload.create({collection: 'persona-cards', data: {app: 'a', tenant: 't', persona: 'mira',
      author: 'u1', visibility: 'private', revision: 1, card: {name: 'Mira'}},
      req: {transactionID: committed}, ...read(owner)})
    await payload.create({collection: 'persona-variants', data: {app: 'a', tenant: 't', persona: 'mira',
      owner: 'u1', variant: 'mine', revision: 1, baseRevision: 1, overrides: {address: 'вы'}},
      req: {transactionID: committed}, ...read(owner)})
    await payload.db.commitTransaction(committed)
    assert.equal((await pool.query('SELECT count(*)::int AS n FROM payload_tx_probe')).rows[0].n, 1)
    assert.equal((await payload.find({collection: 'persona-cards', ...read(owner)})).totalDocs, 1)
    assert.equal((await payload.find({collection: 'persona-cards', ...read(other)})).totalDocs, 0)
    assert.equal((await payload.find({collection: 'persona-cards', ...read(foreign)})).totalDocs, 0)
    assert.equal((await payload.find({collection: 'persona-variants', ...read(other)})).totalDocs, 0)
    await assert.rejects(payload.create({collection: 'persona-cards', data: {app: 'a', tenant: 't', persona: 'mira',
      author: 'u1', visibility: 'private', revision: 1, card: {name: 'Duplicate'}}, ...read(owner)}))
    await assert.rejects(payload.create({collection: 'persona-variants', data: {app: 'a', tenant: 't', persona: 'mira',
      owner: 'u1', variant: 'forged', revision: 1, baseRevision: 1, overrides: {}}, ...read(other)}))
    await assert.rejects(withPayloadTransaction(payload, async tx => {
      await tx.query('INSERT INTO public.payload_tx_probe(id) VALUES ($1)', ['transaction-rollback'])
      await payload.create({collection: 'persona-cards', data: {app: 'a', tenant: 't', persona: 'other',
        author: 'u1', visibility: 'private', revision: 1, card: {name: 'Rollback'}},
        req: {transactionID: tx.id}, ...read(owner)})
      throw new Error('abort')
    }))
    assert.equal((await pool.query('SELECT count(*)::int AS n FROM payload_tx_probe')).rows[0].n, 1)
    assert.equal((await payload.find({collection: 'persona-cards', ...read(owner)})).totalDocs, 1)
    const marker = "x'); DROP TABLE payload_tx_probe; --"
    await withPayloadTransaction(payload, async tx => {
      await tx.query('INSERT INTO public.payload_tx_probe(id) VALUES ($1)', [marker])
      assert.equal((await tx.query('SELECT id FROM public.payload_tx_probe WHERE id=$1 OR id=$1', [marker])).rows[0].id, marker)
    })
    assert.equal((await pool.query('SELECT count(*)::int AS n FROM payload_tx_probe')).rows[0].n, 2)
    const commit = payload.db.commitTransaction
    payload.db.commitTransaction = async id => { await payload.db.rollbackTransaction(id) }
    try {
      await assert.rejects(withPayloadTransaction(payload, async tx => {
        await tx.query('INSERT INTO public.payload_tx_probe(id) VALUES ($1)', ['lost-commit'])
      }), /not confirmed/)
    } finally {
      payload.db.commitTransaction = commit
    }
    assert.equal((await pool.query("SELECT count(*)::int AS n FROM payload_tx_probe WHERE id='lost-commit'")).rows[0].n, 0)
    const scope = {app: 'a', tenant: 't', user: 'u1', principal: 'backend'}
    await withPayloadTransaction(payload, async tx => {
      await writePublication(payload, scope, tx.id, 'vera', 1, 'private', {name: 'Vera'})
      await writeVariant(payload, scope, tx.id, 'vera', 'mine', 1, 1, {address: 'вы'})
      assert.deepEqual(await readPublication(payload, scope, tx.id, 'vera', 1),
        {card: {name: 'Vera'}, author: 'u1', visibility: 'private'})
      assert.deepEqual(await readVariant(payload, scope, tx.id, 'vera', 'mine', 1), {baseRevision: 1, overrides: {address: 'вы'}})
      assert.equal(await readPublication(payload, {...scope, user: 'u2'}, tx.id, 'vera', 1), null)
      assert.equal(await readVariant(payload, {...scope, app: 'b'}, tx.id, 'vera', 'mine', 1), null)
    })
  } finally {
    await payload.destroy()
    await pool.end()
  }
})
