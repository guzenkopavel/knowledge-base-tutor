import { DatabaseSync } from 'node:sqlite'
import { z } from 'zod'

const id = z.string().regex(/^[a-zA-Z0-9_-]{1,64}$/)
const amount = z.number().int().min(0).max(10_000_000)
export const ceiling = z.strictObject({
  tariff: id,
  requests: z.number().int().positive(),
  // Lifetime sum of nominal holds, including those already reconciled.
  // The live combined budget and each single hold remain capped at $10.
  microUsd: z.number().int().nonnegative().max(Number.MAX_SAFE_INTEGER),
  perRequest: amount,
  maxBytes: z.number().int().positive().max(65536),
})
export type Ceiling = z.infer<typeof ceiling>
export type Route = 'G' | 'X' | 'F' | 'tutor' | 'grader' | 'memory'
export type Dispatch = { run: string; slot: string; ordinal: number }

// Single writer in the isolated Voice pilot. Money and request limits are
// independent of the shared live queue. Never expire a charge by wall time.
export class PilotLedger {
  private db: DatabaseSync
  constructor(
    path: string,
    private total: number,
    private requests: number,
  ) {
    amount.parse(total)
    z.number().int().positive().parse(requests)
    this.db = new DatabaseSync(path)
    this.db.exec(`PRAGMA synchronous=FULL;
      CREATE TABLE IF NOT EXISTS dispatch(
        run TEXT,slot TEXT,ordinal INTEGER,route TEXT,tariff TEXT,
        state TEXT,reserve INTEGER,actual INTEGER,bytes INTEGER,status INTEGER,
        started INTEGER,PRIMARY KEY(run,slot,ordinal));
      CREATE TABLE IF NOT EXISTS synthesis(
        run TEXT,slot TEXT,ordinal INTEGER,outcome TEXT,characters INTEGER,
        first_pcm_ms INTEGER,elapsed_ms INTEGER,rate INTEGER,samples INTEGER,
        PRIMARY KEY(run,slot,ordinal));
      CREATE TABLE IF NOT EXISTS router_receipt(
        run TEXT,slot TEXT,ordinal INTEGER, generation TEXT UNIQUE, nano INTEGER,
        PRIMARY KEY(run,slot,ordinal));
      CREATE TABLE IF NOT EXISTS memory_receipt(
        run TEXT,slot TEXT,ordinal INTEGER,nano INTEGER NOT NULL,PRIMARY KEY(run,slot,ordinal));
      CREATE TABLE IF NOT EXISTS billing_window(
        seq INTEGER PRIMARY KEY, run TEXT, through_id INTEGER, covered INTEGER,
        opening INTEGER, closing INTEGER, router_micro INTEGER, xai_bound INTEGER,
        key_tag TEXT, checked INTEGER);
      CREATE TABLE IF NOT EXISTS pause(route TEXT PRIMARY KEY,until_ms INTEGER);
      UPDATE dispatch SET state='unknown' WHERE state='dispatched';
      UPDATE dispatch SET state='unsent',actual=0 WHERE state='reserved';`)
  }
  close() {
    this.db.close()
  }
  pendingReceipts() {
    return this.db
      .prepare(
        `SELECT generation,route FROM router_receipt JOIN dispatch
      USING(run,slot,ordinal) WHERE nano IS NULL`,
      )
      .all() as { generation: string; route: 'G' | 'F' }[]
  }
  receipt(generation: string, nano: number) {
    if (!Number.isSafeInteger(nano) || nano < 0) throw Error('Invalid provider receipt')
    const update = this.db
      .prepare('UPDATE router_receipt SET nano=? WHERE generation=? AND nano IS NULL')
      .run(nano, generation)
    if (update.changes !== 1) throw Error('Missing or duplicate receipt')
  }
  memoryReceipt(run: string, slot: string, nano: number) {
    if (!Number.isSafeInteger(nano) || nano < 0) throw Error('Invalid memory receipt')
    const result = this.db.prepare(
      `INSERT INTO memory_receipt SELECT run,slot,ordinal,? FROM dispatch
       WHERE run=? AND slot=? AND ordinal=0 AND route='memory' AND state='unknown'
       AND rowid>coalesce((SELECT max(through_id) FROM billing_window),0)
       AND ?<=reserve*1000`,
    ).run(nano, run, slot, nano)
    if (result.changes !== 1) throw Error('Unmatched memory receipt')
  }
  // One cumulative account reading, never an invented per-request allocation.
  // No per-route limit or request counter is relaxed by this adjustment.
  snapshot(run: string, opening: number, closing: number, keyTag: string, since: number) {
    id.parse(run)
    id.parse(keyTag)
    if (![opening, closing, since].every((x) => Number.isSafeInteger(x) && x >= 0) || closing < opening)
      throw Error('Invalid cumulative nanodollars')
    this.db.exec('BEGIN IMMEDIATE')
    try {
      const latest = this.db.prepare('SELECT * FROM billing_window ORDER BY seq DESC LIMIT 1').get()
      if (
        latest &&
        (latest.key_tag !== keyTag ||
          latest.opening !== opening ||
          latest.run !== run ||
          Number(latest.closing) > closing)
      )
        throw Error('Changed billing source')
      const rows = this.db
        .prepare(
          `SELECT d.rowid AS idx,d.*,s.characters FROM dispatch d
        LEFT JOIN synthesis s USING(run,slot,ordinal) WHERE d.state!='unsent' ORDER BY d.rowid`,
        )
        .all()
      let xai = 0
      let router = 0
      let newlyBilled = false
      for (const row of rows) {
        if (
          row.run !== run ||
          row.state !== 'unknown' ||
          row.actual !== null ||
          !['G', 'F', 'grader', 'memory', 'tutor', 'X'].includes(String(row.route))
        )
          throw Error('Incomplete or mixed ledger')
        if (row.route === 'X') {
          // Upper bound using the complete serialized request, including
          // JSON, at $15/M. Keep the entire reserve if telemetry is missing.
          const bytes = Number(row.bytes)
          const measured =
            row.tariff === 'dec24-xai-15' &&
            Number(row.characters) > 0 &&
            Number(row.characters) <= bytes &&
            row.status === 200
          xai += measured ? Math.min(Number(row.reserve), 15 * bytes) : Number(row.reserve)
        } else {
          if (Number(row.started) < since && !(row.route === 'F' && row.reserve === 0))
            throw Error('Missing opening balance')
          if (latest && Number(row.idx) > Number(latest.through_id) && Number(row.reserve) > 0)
            newlyBilled = true
          router += Number(row.reserve)
        }
      }
      if (
        latest &&
        (rows.length < Number(latest.covered) ||
          Number(rows[Number(latest.covered) - 1]?.idx) !== Number(latest.through_id))
      )
        throw Error('Missing covered dispatches')
      const receipts = this.db.prepare(
        'SELECT coalesce(sum(nano),0) AS total FROM (SELECT nano FROM router_receipt UNION ALL SELECT nano FROM memory_receipt)',
      ).get()!
      const increment = latest ? closing - Number(latest.closing) : closing - opening
      const recentReceipts = this.db
        .prepare(
          `SELECT coalesce(sum(r.nano),0) AS total
        FROM (SELECT run,slot,ordinal,nano FROM router_receipt UNION ALL
          SELECT run,slot,ordinal,nano FROM memory_receipt) r
        JOIN dispatch d USING(run,slot,ordinal) WHERE d.rowid>?`,
        )
        .get(latest?.through_id ?? 0)!
      if (
        Number(receipts.total) > closing - opening ||
        Number(recentReceipts.total) > increment ||
        (newlyBilled && latest?.closing === closing)
      )
        throw Error('Account update pending')
      const spent = Math.ceil((closing - opening) / 1000)
      if (!rows.length || (router > 0 && spent === 0)) throw Error('Unconfirmed account usage')
      this.db
        .prepare('INSERT INTO billing_window VALUES(NULL,?,?,?,?,?,?,?,?,?)')
        .run(run, rows.at(-1)!.idx, rows.length, opening, closing, spent, xai, keyTag, Date.now())
      this.db.exec('COMMIT')
    } catch (error) {
      this.db.exec('ROLLBACK')
      throw error
    }
  }
  usage(route?: Route) {
    if (!route) {
      const window = this.db.prepare('SELECT * FROM billing_window ORDER BY seq DESC LIMIT 1').get()
      if (window) {
        const tail = this.db
          .prepare(
            `SELECT count(*) AS calls,coalesce(sum(coalesce((m.nano+999)/1000,d.actual,d.reserve)),0) AS spent
          FROM dispatch d LEFT JOIN memory_receipt m USING(run,slot,ordinal)
          WHERE d.rowid>? AND d.state!='unsent'`,
          )
          .get(window.through_id)!
        return {
          calls: Number(window.covered) + Number(tail.calls),
          spent: Number(window.router_micro) + Number(window.xai_bound) + Number(tail.spent),
        }
      }
    }
    return this.db
      .prepare(
        `SELECT count(*) AS calls,coalesce(sum(coalesce(actual,reserve)),0) AS spent
      FROM dispatch WHERE state!='unsent' AND (? IS NULL OR route=?)`,
      )
      .get(route ?? null, route ?? null) as { calls: number; spent: number }
  }
  private paused(route: Route) {
    return this.db.prepare('SELECT 1 FROM pause WHERE route=? AND until_ms>?').get(route, Date.now())
  }
  reserve(key: Dispatch, route: Route, limits: Ceiling, bytes: number) {
    const policy = ceiling.parse(limits)
    const args = [id.parse(key.run), id.parse(key.slot), z.number().int().nonnegative().parse(key.ordinal)]
    if (
      !Number.isSafeInteger(bytes) ||
      bytes < 1 ||
      bytes > policy.maxBytes ||
      (route !== 'F' && !policy.perRequest)
    )
      throw Error('Unpriced dispatch')
    this.db.exec('BEGIN IMMEDIATE')
    try {
      const all = this.usage(),
        profile = this.usage(route)
      if (
        this.paused(route) ||
        all.calls >= this.requests ||
        profile.calls >= policy.requests ||
        all.spent + policy.perRequest > this.total ||
        profile.spent + policy.perRequest > policy.microUsd
      )
        throw Error('Pilot limit')
      this.db
        .prepare("INSERT INTO dispatch VALUES(?,?,?,?,?,'reserved',?,NULL,?,NULL,?)")
        .run(...args, route, policy.tariff, policy.perRequest, bytes, Date.now())
      this.db.exec('COMMIT')
    } catch (error) {
      this.db.exec('ROLLBACK')
      throw error
    }
    const transition = (
      from: string,
      to: string,
      actual: number | null = null,
      status: number | null = null,
    ) => {
      const changed = this.db
        .prepare(
          `UPDATE dispatch SET state=?, actual=?,status=coalesce(?,status)
        WHERE run=? AND slot=? AND ordinal=? AND state=?`,
        )
        .run(to, actual, status, ...args, from)
      if (changed.changes !== 1) throw Error('Invalid dispatch state')
    }
    return {
      release: () => transition('reserved', 'unsent', 0),
      dispatch: () => {
        if (this.paused(route)) throw Error('Profile paused')
        transition('reserved', 'dispatched')
      },
      unknown: (response?: Response) => {
        const status = response?.status
        if (status === 429 || status === 401 || status === 402 || status === 403) {
          const wait = response!.headers.get('retry-after')
          const until = wait && /^\d+$/.test(wait) ? Date.now() + Number(wait) * 1000 : Date.parse(wait ?? '')
          const deadline =
            status === 429 && Number.isFinite(until) && until > Date.now() ? until : Number.MAX_SAFE_INTEGER
          this.db
            .prepare(
              'INSERT INTO pause VALUES(?,?) ON CONFLICT(route) DO UPDATE SET until_ms=max(until_ms,excluded.until_ms)',
            )
            .run(route, deadline)
        }
        transition('dispatched', 'unknown', null, status)
        const generation = response?.headers.get('x-generation-id')
        if ((route === 'G' || route === 'F') && generation && /^gen-[a-zA-Z0-9_-]{5,120}$/.test(generation))
          this.db
            .prepare('INSERT OR IGNORE INTO router_receipt VALUES(?,?,?,?,NULL)')
            .run(...args, generation)
      },
    }
  }
  record(
    key: Dispatch,
    outcome:
      | 'ok'
      | 'timeout'
      | 'cancelled'
      | 'format'
      | 'network'
      | 'access'
      | 'payment'
      | 'quota'
      | 'provider'
      | 'denied',
    characters: number,
    first: number | null,
    elapsed: number,
    rate: number,
    samples: number,
  ) {
    this.db
      .prepare('INSERT INTO synthesis VALUES(?,?,?,?,?,?,?,?,?)')
      .run(key.run, key.slot, key.ordinal, outcome, characters, first, elapsed, rate, samples)
  }
  reconcile(key: Dispatch, actual: number) {
    if (
      this.db
        .prepare(
          `SELECT 1 FROM dispatch WHERE run=? AND slot=? AND ordinal=?
      AND rowid <= (SELECT max(through_id) FROM billing_window)`,
        )
        .get(key.run, key.slot, key.ordinal)
    )
      throw Error('Already included in account window')
    if (!Number.isSafeInteger(actual) || actual < 0) throw Error('Invalid settlement')
    const result = this.db
      .prepare(
        `UPDATE dispatch SET state='settled',actual=?
      WHERE run=? AND slot=? AND ordinal=? AND state='unknown'`,
      )
      .run(actual, key.run, key.slot, key.ordinal)
    if (result.changes !== 1) throw Error('Unknown or settled dispatch')
  }
}
