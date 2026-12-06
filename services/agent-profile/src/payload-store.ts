/** Payload storage for immutable persona publications and personal variants.
 * Scope is supplied only after the HTTP facade authenticates and delegates a subject.
 */
import { buildConfig, getPayload, type CollectionConfig, type Payload, type Where } from 'payload'
import { postgresAdapter } from '@payloadcms/db-postgres'

export type PayloadScope = { app: string; tenant: string; user: string; principal: string }

function subject(user: unknown): PayloadScope | null {
  if (!user || typeof user !== 'object') return null
  const value = user as Partial<PayloadScope>
  return typeof value.app === 'string' && typeof value.tenant === 'string'
    && typeof value.user === 'string' && typeof value.principal === 'string' ? value as PayloadScope : null
}

const cards: CollectionConfig = {
  slug: 'persona-cards',
  indexes: [{fields: ['app', 'tenant', 'persona', 'revision'], unique: true}],
  access: {
    read: ({req}): Where | false => {
      const s = subject(req.user)
      return s ? {and: [{app: {equals: s.app}}, {tenant: {equals: s.tenant}},
        {or: [{visibility: {equals: 'tenant'}}, {author: {equals: s.user}}]}]} : false
    },
    create: ({req, data}) => {
      const s = subject(req.user)
      return !!s && data?.app === s.app && data?.tenant === s.tenant && data?.author === s.user
    },
    update: () => false,
    delete: () => false,
  },
  fields: [
    {name: 'app', type: 'text', required: true}, {name: 'tenant', type: 'text', required: true},
    {name: 'persona', type: 'text', required: true}, {name: 'author', type: 'text', required: true},
    {name: 'visibility', type: 'select', required: true, options: ['tenant', 'private']},
    {name: 'revision', type: 'number', required: true}, {name: 'card', type: 'json', required: true},
  ],
}

const variants: CollectionConfig = {
  slug: 'persona-variants',
  indexes: [{fields: ['app', 'tenant', 'persona', 'owner', 'variant', 'revision'], unique: true}],
  access: {
    read: ({req}): Where | false => {
      const s = subject(req.user)
      return s ? {and: [{app: {equals: s.app}}, {tenant: {equals: s.tenant}}, {owner: {equals: s.user}}]} : false
    },
    create: ({req, data}) => {
      const s = subject(req.user)
      return !!s && data?.app === s.app && data?.tenant === s.tenant && data?.owner === s.user
    },
    // Variants are immutable revisions, not in-place updates.
    update: () => false,
    delete: () => false,
  },
  fields: [
    {name: 'app', type: 'text', required: true}, {name: 'tenant', type: 'text', required: true},
    {name: 'persona', type: 'text', required: true}, {name: 'owner', type: 'text', required: true},
    {name: 'variant', type: 'text', required: true}, {name: 'revision', type: 'number', required: true},
    {name: 'baseRevision', type: 'number', required: true}, {name: 'overrides', type: 'json', required: true},
  ],
}

/** Automatic schema push is restricted to disposable tests; production uses migrations. */
export async function openPayloadStore(databaseUrl: string | undefined, secret: string, testPush = false): Promise<Payload> {
  if ((!databaseUrl && (!process.env.PGHOST || !process.env.PGUSER || !process.env.PGDATABASE)) || secret.length < 32)
    throw new Error('invalid Payload configuration')
  const config = await buildConfig({
    secret,
    db: postgresAdapter({pool: databaseUrl ? {connectionString: databaseUrl} : {}, schemaName: 'agent_payload',
      disableCreateDatabase: true, push: testPush}),
    collections: [cards, variants],
  })
  return getPayload({config})
}

function delegated(s: PayloadScope, transactionID: string | number) {
  return {user: {id: s.principal, collection: 'users', ...s}, overrideAccess: false as const,
    depth: 0, req: {transactionID}}
}

export async function writePublication(payload: Payload, s: PayloadScope, transactionID: string | number,
    persona: string, revision: number, visibility: 'private' | 'tenant', card: Record<string, unknown>) {
  await payload.create({collection: 'persona-cards', data: {app: s.app, tenant: s.tenant, persona,
    author: s.user, visibility, revision, card}, ...delegated(s, transactionID)})
}

export async function readPublication(payload: Payload, s: PayloadScope, transactionID: string | number,
    persona: string, revision: number) {
  const found = await payload.find({collection: 'persona-cards', where: {and: [
    {persona: {equals: persona}}, {revision: {equals: revision}}]}, limit: 2, ...delegated(s, transactionID)})
  if (found.docs.length !== 1) return null
  const item = found.docs[0]
  return {card: item?.card as Record<string, unknown>, author: item?.author as string,
    visibility: item?.visibility as 'private' | 'tenant'}
}

export async function writeVariant(payload: Payload, s: PayloadScope, transactionID: string | number,
    persona: string, variant: string, revision: number, baseRevision: number, overrides: Record<string, unknown>) {
  await payload.create({collection: 'persona-variants', data: {app: s.app, tenant: s.tenant, persona,
    owner: s.user, variant, revision, baseRevision, overrides}, ...delegated(s, transactionID)})
}

export async function readVariant(payload: Payload, s: PayloadScope, transactionID: string | number,
    persona: string, variant: string, revision: number) {
  const found = await payload.find({collection: 'persona-variants', where: {and: [
    {persona: {equals: persona}}, {variant: {equals: variant}}, {revision: {equals: revision}}]},
    limit: 2, ...delegated(s, transactionID)})
  if (found.docs.length !== 1) return null
  const item = found.docs[0]
  return {baseRevision: item?.baseRevision as number, overrides: item?.overrides as Record<string, unknown>}
}
