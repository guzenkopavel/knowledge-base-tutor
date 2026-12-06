/** SQL control adapter for the Agent Profile facade. */
import { createHash, randomUUID } from 'node:crypto'
import type { IncomingMessage, ServerResponse } from 'node:http'
import type { Pool, PoolClient } from 'pg'
import type {Payload} from 'payload'
import { command, id } from './persona-validation.js'
import {readPublication, readVariant, writePublication, writeVariant} from './payload-store.js'
import {withPayloadTransaction} from './payload-transaction.js'

class ApiError extends Error { constructor(readonly status: number, readonly code: string) { super(code) } }
const bad = () => new ApiError(400,'invalid_request')
const hidden = () => new ApiError(404,'not_found')
const conflict = (code = 'version_conflict') => new ApiError(409,code)
const invalid = () => new ApiError(422,'invalid_value')
type Obj = Record<string, any>
function canonical(value: unknown): string {
  if (Array.isArray(value)) return '[' + value.map(canonical).join(',') + ']'
  if (value && typeof value === 'object') return '{' + Object.keys(value).sort().map(k => JSON.stringify(k)+':'+canonical((value as Obj)[k])).join(',') + '}'
  return JSON.stringify(value)
}
async function json(req: IncomingMessage): Promise<unknown> {
  const chunks: Buffer[] = []; let size = 0
  for await (const part of req) { const chunk = Buffer.from(part); size += chunk.length; if (size > 65536) throw bad(); chunks.push(chunk) }
  try { return JSON.parse(Buffer.concat(chunks).toString('utf8')) } catch { throw bad() }
}
function send(res: ServerResponse, status: number, data: unknown) { res.writeHead(status, {'content-type':'application/json'}); res.end(JSON.stringify(data)) }
type Db = Pick<PoolClient, 'query'>
async function scope(db: Db, authorization: string, permission: string, headers: IncomingMessage['headers']) {
  const match = /^Bearer ([^ ]+)$/i.exec(authorization)
  if (!match?.[1] || authorization.length > 8192) throw new ApiError(401,'unauthenticated')
  const hash = createHash('sha256').update(match[1]).digest()
  const result = await db.query(`SELECT c.app_id,c.principal,c.permissions,t.tenant_id
    FROM credentials c JOIN credential_tenants t ON (t.credential_digest,t.app_id)=(c.credential_digest,c.app_id)
    JOIN applications a ON a.app_id=c.app_id JOIN application_tenants atn ON (atn.app_id,atn.tenant_id)=(t.app_id,t.tenant_id)
    WHERE c.credential_digest=$1 AND c.revoked_at IS NULL ORDER BY t.tenant_id FOR SHARE OF c,t,a,atn`,[hash])
  if (!result.rowCount) throw new ApiError(401,'unauthenticated')
  if (!result.rows[0].permissions.includes(permission)) throw new ApiError(403,'forbidden')
  const tenant = headers['x-companion-tenant'], user = headers['x-companion-user']
  if ((tenant !== undefined && (typeof tenant !== 'string' || !id(tenant))) ||
      (user !== undefined && (typeof user !== 'string' || !id(user)))) throw bad()
  const tenants = tenant ? result.rows.filter(row => row.tenant_id === tenant) : result.rows
  if (tenants.length !== 1) throw new ApiError(403,'forbidden')
  const row = tenants[0]
  const subjects = await db.query(`SELECT user_id FROM service_subject_grants
    WHERE (app_id,tenant_id,principal)=($1,$2,$3) ORDER BY user_id FOR SHARE`,[row.app_id,row.tenant_id,row.principal])
  const selected = user ? subjects.rows.filter(subject => subject.user_id === user) : subjects.rows
  if (selected.length !== 1) throw new ApiError(403,'forbidden')
  return {app: row.app_id as string, tenant: row.tenant_id as string, principal: row.principal as string,
    user: selected[0].user_id as string, canPublishTenant: row.permissions.includes('persona.publish_tenant') as boolean}
}
type Scope = Awaited<ReturnType<typeof scope>>
async function persona(db: Db, s: Scope, pid: string, author = false, allowRetired = false) {
  const r = await db.query(`SELECT author_user,visibility,current_revision,retired FROM agent_personas
    WHERE (app_id,tenant_id,persona_id)=($1,$2,$3) FOR UPDATE`,[s.app,s.tenant,pid])
  const p = r.rows[0]
  if (!p || (p.retired && !allowRetired) || (p.visibility === 'private' && p.author_user !== s.user) || (author && p.author_user !== s.user)) throw hidden()
  p.current_revision = Number(p.current_revision)
  return p
}
async function version(db: Db, s: Scope, pid: string, revision: number, payload?: Payload, tx?: string | number) {
  const r = await db.query(`SELECT v.card,p.author_user,p.visibility FROM agent_persona_versions v
    JOIN agent_personas p USING (app_id,tenant_id,persona_id)
    WHERE (v.app_id,v.tenant_id,v.persona_id,v.revision)=($1,$2,$3,$4)`,[s.app,s.tenant,pid,revision])
  if (!r.rowCount) throw hidden()
  if (payload && tx !== undefined) {
    const publication = await readPublication(payload, s, tx, pid, revision)
    if (!publication || publication.author !== r.rows[0].author_user ||
        publication.visibility !== r.rows[0].visibility || canonical(publication.card) !== canonical(r.rows[0].card))
      throw new ApiError(503,'unavailable')
    return publication.card as Obj
  }
  return r.rows[0].card as Obj
}
async function intention(db: Db, s: Scope, operation: string, key: string, body: unknown, run: () => Promise<Obj>) {
  const args = [s.app,s.tenant,s.principal,s.user,operation,key]
  await db.query('SELECT pg_advisory_xact_lock(hashtextextended($1,0))',[canonical(args)])
  await db.query(`DELETE FROM agent_persona_intentions WHERE (app_id,tenant_id,principal,user_id,operation,intention_key)=($1,$2,$3,$4,$5,$6)
    AND created_at < clock_timestamp()-interval '24 hours'`,args)
  const hash = createHash('sha256').update(canonical(body)).digest()
  const prior = await db.query('SELECT body_hash,response FROM agent_persona_intentions WHERE (app_id,tenant_id,principal,user_id,operation,intention_key)=($1,$2,$3,$4,$5,$6)',args)
  if (prior.rowCount) { if (!hash.equals(prior.rows[0].body_hash)) throw conflict('idempotency_conflict'); return prior.rows[0].response }
  const response = await run()
  await db.query('INSERT INTO agent_persona_intentions(app_id,tenant_id,principal,user_id,operation,intention_key,body_hash,response) VALUES ($1,$2,$3,$4,$5,$6,$7,$8)',[...args,hash,response])
  return response
}
async function pagination(db: Db, s: Scope, url: URL, kind: string, pid: string | null) {
  const rawLimit = url.searchParams.get('limit') ?? '25'; const cursor = url.searchParams.get('cursor')
  if (!/^[0-9]+$/.test(rawLimit) || Number(rawLimit)<1 || Number(rawLimit)>100 || (cursor && !id(cursor))) throw bad()
  if ([...url.searchParams.keys()].some(k => !['limit','cursor'].includes(k))) throw bad()
  const limit = Number(rawLimit); let after = ''
  if (cursor) {
    const r = await db.query(`SELECT after_key FROM agent_persona_cursors WHERE cursor_id=$1 AND app_id=$2 AND tenant_id=$3
      AND principal=$4 AND user_id=$5 AND kind=$6 AND persona_id IS NOT DISTINCT FROM $7 AND page_limit=$8 AND expires_at>clock_timestamp()`,
      [cursor,s.app,s.tenant,s.principal,s.user,kind,pid,limit])
    if (!r.rowCount) throw conflict('stale_context')
    after = r.rows[0].after_key
  }
  return {limit,after}
}
async function page(db: Db, s: Scope, kind: string, pid: string | null, limit: number, rows: Obj[], getKey: (r: Obj) => string) {
  let next: string | null = null
  if (rows.length > limit) {
    const last = rows[limit-1]; if (!last) throw new Error('missing page boundary')
    next = 'ac'+randomUUID().replaceAll('-','')
    await db.query('INSERT INTO agent_persona_cursors(cursor_id,app_id,tenant_id,principal,user_id,kind,persona_id,page_limit,after_key) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9)',[next,s.app,s.tenant,s.principal,s.user,kind,pid,limit,getKey(last)])
  }
  return {items: rows.slice(0,limit), next_cursor: next}
}
export async function handlePersona(req: IncomingMessage, res: ServerResponse, pool: Pool, url: URL, payloadStore?: Payload): Promise<boolean> {
  if (!url.pathname.startsWith('/v1/personas')) return false
  const parts = url.pathname.split('/').slice(2)
  const pid = parts[1]; const third = parts[2]; const fourth = parts[3]
  if (parts[0] !== 'personas' || parts.length > 4 || (pid !== undefined && !id(pid)) || (fourth !== undefined && !id(fourth))) { send(res,404,{code:'not_found',message:'Not found'}); return true }
  let op = ''
  if (parts.length === 1 && req.method === 'GET') op='list'
  else if (parts.length === 1 && req.method === 'POST') op='create'
  else if (parts.length === 3 && third === 'versions' && req.method === 'POST') op='publish'
  else if (parts.length === 3 && third === 'versions' && req.method === 'GET') op='versions'
  else if (parts.length === 4 && third === 'versions' && req.method === 'GET' && /^\d+$/.test(fourth ?? '')) op='version'
  else if (parts.length === 4 && third === 'variants' && req.method === 'PUT') op='variant'
  else if (parts.length === 3 && third === 'variants' && req.method === 'GET') op='variants'
  else if (parts.length === 3 && third === 'resolve' && req.method === 'POST') op='resolve'
  else if (parts.length === 3 && third === 'retirement' && req.method === 'POST') op='retire'
  if (!op) { send(res,404,{code:'not_found',message:'Not found'}); return true }
  const permission = ['create','publish','retire'].includes(op) ? 'persona.author' : ['variant','variants'].includes(op) ? 'persona.customize' : 'persona.read'
  const mutating = ['create','publish','retire','variant'].includes(op)
  const key = req.headers['idempotency-key']
  try {
    if (mutating && (typeof key !== 'string' || key.length < 1 || key.length > 128)) throw bad()
    let body: Obj = {}
    if (mutating || op === 'resolve') {
      const value = await json(req)
      if (!command(value, op === 'variant' ? 'variant' : op as 'create'|'publish'|'retire'|'resolve')) throw bad()
      body = value
    }
    const perform = async (db: Db, tx?: string | number) => {
      const s = await scope(db, req.headers.authorization ?? '', permission, req.headers)
      const active = await db.query('SELECT adapter FROM agent_profile_app_adapters WHERE app_id=$1 FOR SHARE',[s.app])
      if (!active.rowCount || (active.rows[0].adapter === 'payload' && !payloadStore)) throw new ApiError(503,'unavailable')
      // A Payload-capable process serves both adapter choices in the same DB transaction.
      const payload = active.rows[0].adapter === 'payload' ? payloadStore : undefined
      let out: Obj; let status = 200
      if (op === 'create') {
        if (body.visibility === 'tenant' && !s.canPublishTenant) throw new ApiError(403,'forbidden')
        status = 201
        out = await intention(db,s,'create',key as string,body,async () => {
          const inserted = await db.query(`INSERT INTO agent_personas(app_id,tenant_id,persona_id,author_user,visibility,current_revision)
            VALUES ($1,$2,$3,$4,$5,1) ON CONFLICT DO NOTHING RETURNING persona_id`,[s.app,s.tenant,body.persona_id,s.user,body.visibility])
          if (!inserted.rowCount) throw conflict()
          await db.query('INSERT INTO agent_persona_versions(app_id,tenant_id,persona_id,revision,card) VALUES ($1,$2,$3,1,$4)',[s.app,s.tenant,body.persona_id,body.card])
          if (payload && tx !== undefined) await writePublication(payload,s,tx,body.persona_id,1,body.visibility,body.card)
          return {persona_id:body.persona_id,revision:1,visibility:body.visibility,card:body.card}
        })
        await persona(db,s,body.persona_id)
      } else if (op === 'list') {
        const {limit,after} = await pagination(db,s,url,'list',null)
        const rows = (await db.query(`SELECT p.persona_id,p.current_revision AS revision,v.card->>'name' AS name FROM agent_personas p
          JOIN agent_persona_versions v ON (v.app_id,v.tenant_id,v.persona_id,v.revision)=(p.app_id,p.tenant_id,p.persona_id,p.current_revision)
          WHERE p.app_id=$1 AND p.tenant_id=$2 AND NOT p.retired AND (p.visibility='tenant' OR p.author_user=$3)
          AND p.persona_id>$4 ORDER BY p.persona_id LIMIT $5`,[s.app,s.tenant,s.user,after,limit+1])).rows
        for (const r of rows) { r.revision=Number(r.revision); if (payload && tx !== undefined) r.name=(await version(db,s,r.persona_id,r.revision,payload,tx)).name }
        out=await page(db,s,'list',null,limit,rows,r=>r.persona_id)
      } else {
        if (!pid) throw hidden()
        const p = await persona(db,s,pid,op === 'publish' || op === 'retire',op === 'retire')
        if (op === 'publish') {
          if (p.visibility === 'tenant' && !s.canPublishTenant) throw new ApiError(403,'forbidden')
          status=201; out=await intention(db,s,'publish:'+pid,key as string,body,async () => {
            if (body.expected_revision !== p.current_revision) throw conflict()
            const revision=p.current_revision+1
            await db.query('UPDATE agent_personas SET current_revision=$4 WHERE (app_id,tenant_id,persona_id)=($1,$2,$3)',[s.app,s.tenant,pid,revision])
            await db.query('INSERT INTO agent_persona_versions(app_id,tenant_id,persona_id,revision,card) VALUES ($1,$2,$3,$4,$5)',[s.app,s.tenant,pid,revision,body.card])
            if (payload && tx !== undefined) await writePublication(payload,s,tx,pid,revision,p.visibility,body.card)
            return {persona_id:pid,revision,visibility:p.visibility,card:body.card}
          })
        } else if (op === 'retire') {
          out=await intention(db,s,'retire:'+pid,key as string,body,async () => {
            if (p.retired) throw hidden()
            if (body.expected_revision !== p.current_revision) throw conflict()
            const revision=p.current_revision+1
            await db.query('UPDATE agent_personas SET current_revision=$4,retired=true WHERE (app_id,tenant_id,persona_id)=($1,$2,$3)',[s.app,s.tenant,pid,revision])
            return {persona_id:pid,revision,state:'retired'}
          })
        } else if (op === 'version') {
          const revision=Number(fourth); if (!Number.isSafeInteger(revision) || revision < 1) throw bad()
          out={persona_id:pid,revision,visibility:p.visibility,card:await version(db,s,pid,revision,payload,tx)}
        } else if (op === 'versions') {
          const {limit,after}=await pagination(db,s,url,'versions',pid)
          const rows=(await db.query(`SELECT persona_id,revision,card->>'name' AS name FROM agent_persona_versions
            WHERE (app_id,tenant_id,persona_id)=($1,$2,$3) AND revision>$4 ORDER BY revision LIMIT $5`,[s.app,s.tenant,pid,after || '0',limit+1])).rows
          for (const r of rows) { r.revision=Number(r.revision); if (payload && tx !== undefined) r.name=(await version(db,s,pid,r.revision,payload,tx)).name }
          out=await page(db,s,'versions',pid,limit,rows,r=>String(r.revision))
        } else if (op === 'variant') {
          out=await intention(db,s,'variant:'+pid+':'+fourth,key as string,body,async () => {
            const base=await version(db,s,pid,body.base_revision,payload,tx)
            if (Object.keys(body.overrides).some(field => !base.editable.includes(field))) throw invalid()
            const prior=await db.query(`SELECT revision FROM agent_persona_variants WHERE
              (app_id,tenant_id,persona_id,owner_user,variant_id)=($1,$2,$3,$4,$5) FOR UPDATE`,[s.app,s.tenant,pid,s.user,fourth])
            const previous=prior.rowCount ? Number(prior.rows[0].revision) : 0
            if (body.expected_revision !== previous) throw conflict()
            const revision=previous+1
            await db.query(`INSERT INTO agent_persona_variants(app_id,tenant_id,persona_id,owner_user,variant_id,revision,base_revision,overrides)
              VALUES ($1,$2,$3,$4,$5,$6,$7,$8) ON CONFLICT (app_id,tenant_id,persona_id,owner_user,variant_id)
              DO UPDATE SET revision=excluded.revision,base_revision=excluded.base_revision,overrides=excluded.overrides`,[s.app,s.tenant,pid,s.user,fourth,revision,body.base_revision,body.overrides])
            if (payload && tx !== undefined) await writeVariant(payload,s,tx,pid,fourth!,revision,body.base_revision,body.overrides)
            return {persona_id:pid,variant_id:fourth,revision,base_revision:body.base_revision,overrides:body.overrides}
          })
        } else if (op === 'variants') {
          const {limit,after}=await pagination(db,s,url,'variants',pid)
          const rows=(await db.query(`SELECT persona_id,variant_id,revision,base_revision,overrides FROM agent_persona_variants
            WHERE (app_id,tenant_id,persona_id,owner_user)=($1,$2,$3,$4) AND variant_id>$5 ORDER BY variant_id LIMIT $6`,[s.app,s.tenant,pid,s.user,after,limit+1])).rows
          for (const r of rows) {
            r.revision=Number(r.revision);r.base_revision=Number(r.base_revision)
            if (payload && tx !== undefined) { const item=await readVariant(payload,s,tx,pid,r.variant_id,r.revision); if (!item || item.baseRevision !== r.base_revision || canonical(item.overrides) !== canonical(r.overrides)) throw new ApiError(503,'unavailable'); r.base_revision=item.baseRevision; r.overrides=item.overrides }
          }
          out=await page(db,s,'variants',pid,limit,rows,r=>r.variant_id)
        } else {
          let baseRevision=body.base_revision ?? p.current_revision; let variantRevision=null; let overrides={}
          if (body.variant_id) {
            const variant=await db.query(`SELECT revision,base_revision,overrides FROM agent_persona_variants WHERE
              (app_id,tenant_id,persona_id,owner_user,variant_id)=($1,$2,$3,$4,$5)`,[s.app,s.tenant,pid,s.user,body.variant_id])
            if (!variant.rowCount) throw hidden()
            const v=variant.rows[0]; variantRevision=Number(v.revision)
            if ((body.expected_variant_revision && body.expected_variant_revision !== variantRevision) ||
                (body.base_revision && body.base_revision !== Number(v.base_revision))) throw conflict()
            baseRevision=Number(v.base_revision); overrides=v.overrides
            if (payload && tx !== undefined) { const item=await readVariant(payload,s,tx,pid,body.variant_id,variantRevision); if (!item || item.baseRevision !== baseRevision || canonical(item.overrides) !== canonical(overrides)) throw new ApiError(503,'unavailable'); baseRevision=item.baseRevision; overrides=item.overrides }
          }
          const base=await version(db,s,pid,baseRevision,payload,tx)
          out={persona_id:pid,base_revision:baseRevision,variant_id:body.variant_id ?? null,variant_revision:variantRevision,
               card:{...base,tone:{...base.tone,...overrides}}}
        }
      }
      return {status,out}
    }
    let result: {status: number; out: Obj}
    if (payloadStore) {
      result = await withPayloadTransaction(payloadStore, tx => perform(tx as unknown as Db,tx.id))
    } else {
      const db = await pool.connect()
      try { await db.query('BEGIN'); result = await perform(db); await db.query('COMMIT') }
      catch (e) { await db.query('ROLLBACK'); throw e } finally { db.release() }
    }
    send(res,result.status,result.out)
  } catch (e) {
    if (e instanceof ApiError) send(res,e.status,{code:e.code,message:e.code.replaceAll('_',' ')})
    else send(res,503,{code:'unavailable',message:'Agent profile storage unavailable'})
  }
  return true
}
