import assert from 'node:assert/strict'
import { randomBytes } from 'node:crypto'
import { buildConfig, getPayload } from 'payload'
import { postgresAdapter } from '@payloadcms/db-postgres'

// Use an empty disposable database. Payload creates its tables on startup.
const cfg = await buildConfig({
  secret: randomBytes(32).toString('hex'),
  db: postgresAdapter({ pool: { connectionString: process.env.PILOT_DATABASE_URL }, push: true }),
  collections: [
    { slug: 'personas', versions: { maxPerDoc: 0 },
      access: { read: () => ({ available: { equals: true } }), readVersions: () => true },
      fields: [
        { name: 'voice', type: 'text', required: true },
        { name: 'available', type: 'checkbox', defaultValue: true },
      ] },
    { slug: 'variants', access: { read: ({ req }) => req.user ? { owner: { equals: req.user.id } } : false },
      fields: [
        { name: 'owner', type: 'number', required: true },
        { name: 'persona', type: 'relationship', relationTo: 'personas', required: true },
        { name: 'baseRevision', type: 'number', required: true },
        { name: 'address', type: 'text', required: true },
      ] },
  ],
})
const payload = await getPayload({ config: cfg })
try {
  const owner = { collection: 'users', id: 101 }
  const reader = { user: owner, overrideAccess: false, depth: 0 }
  const mira = await payload.create({ collection: 'personas', data: { voice: 'спокойный' } })
  const history = await payload.findVersions({
    collection: 'personas', where: { parent: { equals: mira.id } }, ...reader,
  })
  const v1 = history.docs[0].id
  const variant = await payload.create({ collection: 'variants', data: {
    owner: owner.id, persona: mira.id, baseRevision: v1, address: 'вы',
  } })
  async function resolve() {
    const saved = await payload.findByID({ collection: 'variants', id: variant.id, ...reader })
    const current = await payload.find({
      collection: 'personas', where: { id: { equals: saved.persona } }, ...reader,
    })
    if (!current.docs.length) return null
    const prior = await payload.findVersionByID({
      collection: 'personas', id: saved.baseRevision, ...reader,
    })
    assert.equal(prior.parent, saved.persona)
    return { voice: prior.version.voice, address: saved.address }
  }
  assert.deepEqual(await resolve(), { voice: 'спокойный', address: 'вы' })
  await payload.update({ collection: 'personas', id: mira.id, data: { voice: 'энергичный' } })
  assert.deepEqual(await resolve(), { voice: 'спокойный', address: 'вы' })
  const stranger = await payload.find({
    collection: 'variants', ...reader, user: { ...owner, id: 202 },
  })
  assert.equal(stranger.totalDocs, 0)
  await payload.update({ collection: 'personas', id: mira.id, data: { available: false } })
  assert.equal(await resolve(), null)
  console.log('PASS pinned v1, retained after v2, isolated owner, revoked on withdrawal')
} finally {
  await payload.destroy()
}
