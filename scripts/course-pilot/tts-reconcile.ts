/** Run offline with the same private credential file used since start-usage.
 * No secret, account name or individual student identifier in the report.
 */
import { DatabaseSync } from 'node:sqlite'
import { parseEnv } from 'node:util'
import { createHash } from 'node:crypto'
import { existsSync, writeFileSync, readFileSync, lstatSync } from 'node:fs'
import { join, isAbsolute } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { claimTtsOwner } from '../../services/voice-api/src/providers/tts-owner.ts'
import { PilotLedger } from '../../services/voice-api/src/providers/pilot-ledger.ts'

const dir = process.env.COURSES_TTS_DIRECTORY!
const file = process.env.COURSES_TTS_CREDENTIALS!
const stat = lstatSync(dir)
if (
  !isAbsolute(dir) ||
  !stat.isDirectory() ||
  stat.uid !== process.getuid?.() ||
  (stat.mode & 0o777) !== 0o700 ||
  !isAbsolute(file)
)
  throw Error('Private pilot directory required')
const base = join(dir, 'start-usage')
const start = process.argv[2] === '--start'
if (process.argv.length !== (start ? 3 : 2)) throw Error('Unexpected reconciliation option')
if (process.env.COURSES_ROUTER_ENV && process.env.COURSES_ROUTER_ENV !== file)
  throw Error('Verify shared OpenRouter account for all paid routes')
const key = parseEnv(readFileSync(file, 'utf8')).OPENROUTER_API_KEY
if (!key) throw Error('Missing credential')
function nanos(value: string) {
  if (!/^\d+(\.\d{1,9})?$/.test(value)) throw Error('Unexpected statement precision')
  const [whole, part = ''] = value.split('.')
  return Number(whole + part.padEnd(9, '0'))
}
async function balance() {
  const response = await fetch('https://openrouter.ai/api/v1/key', {
    headers: { Authorization: 'Bearer ' + key },
    redirect: 'error',
    signal: AbortSignal.timeout(12000),
  })
  if (!response.ok) throw Error('Account usage unavailable')
  const { data } = (await response.json()) as { data: { usage: number; byok_usage: number } }
  if (data.byok_usage !== 0) throw Error('Additional billing sources')
  return nanos(String(data.usage))
}
const release = await claimTtsOwner({
  kind: 'offline',
  groups: ['persea-course-pilot-writer-' + stat.dev + '-' + stat.ino],
})
try {
  // claimTtsOwner excludes a live writer even when a stopped server left a socket behind.
  const path = join(dir, 'cost.sqlite')
  if (start) {
    if (existsSync(path) || existsSync(base)) throw Error('Existing experiment')
    const initial = await balance()
    writeFileSync(base, (initial / 1e9).toFixed(9), { flag: 'wx', mode: 0o600 })
    console.log('Opening account usage saved')
  } else {
    const since = Math.floor(lstatSync(base).mtimeMs)
    if (lstatSync(file).mtimeMs > since) throw Error('Verify original credential before reconciling')
    if (!lstatSync(path).isFile()) throw Error('Missing ledger')
    const cfg = JSON.parse(readFileSync(join(dir, 'pilot.json'), 'utf8'))
    const opening = nanos(readFileSync(base, 'utf8').trim())
    // The provider can publish several identical readings before the last
    // two completions appear. Reject premature reconciliation after a run.
    const reader = new DatabaseSync(path, { readOnly: true })
    try {
      const last = reader.prepare("SELECT max(started) AS sent FROM dispatch WHERE state!='unsent'").get()
      if (!last?.sent || Date.now() - Number(last.sent) < 90000)
        throw Error('Wait at least 90 seconds after final dispatch before reading the account')
    } finally {
      reader.close()
    }
    const closing = await balance()
    await delay(30000)
    if ((await balance()) !== closing) throw Error('Account still changing')
    const ledger = new PilotLedger(path, cfg.total, cfg.requests)
    try {
      for (const { generation, route } of ledger.pendingReceipts()) {
        const res = await fetch(
          'https://openrouter.ai/api/v1/generation?id=' + encodeURIComponent(generation),
          {
            headers: { Authorization: 'Bearer ' + key },
            redirect: 'error',
            signal: AbortSignal.timeout(12000),
          },
        )
        if (!res.ok) {
          console.log(route, 'receipt unavailable', res.status)
          continue
        }
        const { data } = (await res.json()) as { data: { id: string; total_cost: number; model: string } }
        if (
          data.id !== generation ||
          typeof data.total_cost !== 'number' ||
          !(route === 'F' ? data.model?.startsWith('fish-audio/') : data.model?.startsWith('google/'))
        )
          throw Error('Incorrect provider receipt')
        ledger.receipt(generation, nanos(String(data.total_cost)))
        console.log(route, 'receipt USD', data.total_cost)
      }
      const before = ledger.usage()
      ledger.snapshot(cfg.run, opening, closing, createHash('sha256').update(key).digest('hex'), since)
      const after = ledger.usage()
      console.log(
        JSON.stringify({ before, after, available: cfg.total - after.spent, routerNano: closing - opening }),
      )
    } finally {
      ledger.close()
    }
  }
} finally {
  await release()
}
