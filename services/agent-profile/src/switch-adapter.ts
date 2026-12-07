/** Operator-controlled atomic transfer and adapter cutover. */
import {openPayloadStore, readPublication, readVariant, writePublication, writeVariant} from './payload-store.js'
import {withPayloadTransaction} from './payload-transaction.js'

function canonical(value: any): string {
  if (Array.isArray(value)) return '[' + value.map(canonical).join(',') + ']'
  if (value && typeof value === 'object') return '{' + Object.keys(value).sort().map(k => JSON.stringify(k)+':'+canonical(value[k])).join(',') + '}'
  return JSON.stringify(value)
}
function revision(value: unknown): number {
  const n = Number(value)
  if (!Number.isSafeInteger(n) || n < 1) throw new Error('invalid stored revision')
  return n
}

async function main() {
  const target = process.argv[2]
  if (target !== 'sql' && target !== 'payload') throw new Error('expected adapter sql or payload')
  const selection = process.argv[3]
  if (process.argv.length > 4 || (selection && selection !== '--default' && !/^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/.test(selection)))
    throw new Error('expected an application ID or --default')
  const payload = await openPayloadStore(process.env.DATABASE_URL, process.env.PAYLOAD_SECRET ?? '')
  try {
    await withPayloadTransaction(payload, async tx => {
      if (!selection) await tx.query('LOCK TABLE applications IN SHARE MODE')
      if (!selection || selection === '--default') {
        const current = await tx.query('SELECT adapter FROM agent_profile_adapter_state WHERE singleton=true FOR UPDATE')
        if (current.rows.length !== 1) throw new Error('missing adapter state')
        await tx.query('UPDATE agent_profile_adapter_state SET adapter=$1,generation=generation+1 WHERE singleton=true AND adapter<>$1', [target])
      }
      if (selection === '--default') return
      const current = selection
        ? await tx.query('SELECT app_id,adapter FROM agent_profile_app_adapters WHERE app_id=$1 FOR UPDATE',[selection])
        : await tx.query('SELECT app_id,adapter FROM agent_profile_app_adapters ORDER BY app_id FOR UPDATE')
      if (selection && current.rows.length !== 1) throw new Error('unknown application')
      const apps = current.rows.map(row => row.app_id)
      if (target === 'payload') {
        // Requests take the shared state lock before any data access; the exclusive
        // lock above waits for them and stops new ones until cutover commits.
        const publications = await tx.query(`SELECT p.app_id,p.tenant_id,p.persona_id,p.author_user,p.visibility,v.revision,v.card
          FROM agent_personas p JOIN agent_persona_versions v USING (app_id,tenant_id,persona_id)
          WHERE p.app_id IN (SELECT jsonb_array_elements_text($1::jsonb)) ORDER BY p.app_id,p.tenant_id,p.persona_id,v.revision`,[apps])
        for (const row of publications.rows) {
          const s = {app: row.app_id, tenant: row.tenant_id, user: row.author_user, principal: 'adapter-migration'}
          const rev = revision(row.revision)
          const prior = await readPublication(payload,s,tx.id,row.persona_id,rev)
          if (prior && (prior.author !== row.author_user || prior.visibility !== row.visibility ||
              canonical(prior.card) !== canonical(row.card))) throw new Error('publication mismatch')
          if (!prior) await writePublication(payload,s,tx.id,row.persona_id,rev,row.visibility,row.card)
        }
        const variants = await tx.query(`SELECT app_id,tenant_id,persona_id,owner_user,variant_id,revision,base_revision,overrides
          FROM agent_persona_variants WHERE app_id IN (SELECT jsonb_array_elements_text($1::jsonb)) ORDER BY app_id,tenant_id,persona_id,owner_user,variant_id`,[apps])
        for (const row of variants.rows) {
          const s = {app: row.app_id, tenant: row.tenant_id, user: row.owner_user, principal: 'adapter-migration'}
          const rev = revision(row.revision), base = revision(row.base_revision)
          const prior = await readVariant(payload,s,tx.id,row.persona_id,row.variant_id,rev)
          if (prior && (prior.baseRevision !== base || canonical(prior.overrides) !== canonical(row.overrides))) throw new Error('variant mismatch')
          if (!prior) await writeVariant(payload,s,tx.id,row.persona_id,row.variant_id,rev,base,row.overrides)
        }
      }
      await tx.query(`UPDATE agent_profile_app_adapters SET adapter=$1,generation=generation+1
        WHERE app_id IN (SELECT jsonb_array_elements_text($2::jsonb)) AND adapter<>$1`, [target,apps])
    })
    console.log('adapter cutover committed')
  } finally {
    await payload.destroy()
  }
}

main().then(() => process.exit(0)).catch(error => {
  console.error(error instanceof Error ? error.message : 'adapter cutover failed')
  process.exit(1)
})
