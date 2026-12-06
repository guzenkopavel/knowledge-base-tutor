/** Run facade control SQL and Payload Local API calls in one PostgreSQL transaction. */
import {sql, type SQL} from '@payloadcms/db-postgres/drizzle'
import type {Payload} from 'payload'
import {randomUUID} from 'node:crypto'

type Rows = {rows: any[]; rowCount: number | null}
export type PayloadTransaction = {
  id: string | number
  query: (statement: string, parameters?: unknown[]) => Promise<Rows>
}

// The statement is static repository code. Values stay bound parameters and are
// never interpolated into SQL; repeated PostgreSQL placeholders are supported.
function bound(statement: string, parameters: unknown[]): SQL {
  const pieces: SQL[] = []
  let end = 0
  for (const match of statement.matchAll(/\$(\d+)/g)) {
    const position = match.index
    const index = Number(match[1]) - 1
    if (index < 0 || index >= parameters.length) throw new Error('missing SQL parameter')
    pieces.push(sql.raw(statement.slice(end, position)))
    const original = parameters[index]
    const value = original !== null && typeof original === 'object' && !Buffer.isBuffer(original)
      && !(original instanceof Date) ? JSON.stringify(original) : original
    pieces.push(sql`${value}`)
    end = position + match[0].length
  }
  pieces.push(sql.raw(statement.slice(end)))
  return sql.join(pieces, sql.raw(''))
}

export async function withPayloadTransaction<T>(payload: Payload, run: (tx: PayloadTransaction) => Promise<T>): Promise<T> {
  const id = await payload.db.beginTransaction()
  if (id === null) throw new Error('Payload transactions unavailable')
  const receipt = randomUUID()
  try {
    const session = payload.db.sessions?.[id]
    if (!session) throw new Error('Payload transaction session unavailable')
    const database = session.db as {execute: (query: SQL) => Promise<Rows>}
    const query = (statement: string, parameters: unknown[] = []) => database.execute(bound(statement, parameters))
    const result = await run({id, query})
    await query('INSERT INTO public.agent_payload_commit_receipts(receipt_id) VALUES ($1)', [receipt])
    await payload.db.commitTransaction(id)
    const check = await payload.db.pool.query('SELECT 1 FROM public.agent_payload_commit_receipts WHERE receipt_id=$1', [receipt])
    if (!check.rowCount) throw new Error('Payload transaction was not confirmed')
    // Cleanup is best effort. A crash leaves only a content-free random receipt.
    await payload.db.pool.query('DELETE FROM public.agent_payload_commit_receipts WHERE receipt_id=$1', [receipt]).catch(() => {})
    return result
  } catch (error) {
    await payload.db.rollbackTransaction(id)
    throw error
  }
}
