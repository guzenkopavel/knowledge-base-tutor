import { spawnSync } from 'node:child_process'
import { parseEnv } from 'node:util'
import { randomUUID } from 'node:crypto'
import { createServer } from 'node:net'
import { once } from 'node:events'
import { unlinkSync, existsSync, chmodSync, lstatSync, readFileSync } from 'node:fs'
import { join, isAbsolute } from 'node:path'
import { z } from 'zod'
import { courseSpeech, type Cloud, type CourseStream } from './course-speech.ts'
import { claimTtsOwner } from './tts-owner.ts'
import { quotaGroup } from './tts-budget.ts'
import { PilotLedger, ceiling } from './pilot-ledger.ts'

const command = z.strictObject({
  callId: z.string().min(1).max(128),
  revision: z.number().int().nonnegative(),
  profile: z.enum(['G', 'X', 'F', 'L']),
  slot: z.string().uuid(),
})
const manifest = z.strictObject({
  run: z.string().uuid(),
  total: z.number().int().positive().max(10_000_000),
  requests: z.number().int().positive(),
  googleRoute: z.enum(['google-vertex/global', 'google-ai-studio']),
  fishVoice: z.literal('c35aeeb5f9c145199fbffdbc2ef8ed95').optional(),
  grader: ceiling.optional(),
  tutor: ceiling.optional(),
  memory: ceiling.optional(),
  profiles: z.strictObject({ G: ceiling.optional(), X: ceiling.optional(), F: ceiling.optional() }),
})
type Binding = { stop: () => void; revision: number; stream?: CourseStream }
export class PilotCalls {
  private calls = new Map<string, Binding>()
  constructor(private create: (profile: Cloud, slot: string) => CourseStream) {}
  open(id: string, stop: () => void, signal: AbortSignal) {
    signal.throwIfAborted()
    if (this.calls.has(id)) throw Error('Already bound')
    const binding: Binding = { stop, revision: 0 }
    this.calls.set(id, binding)
    signal.addEventListener('abort', () => this.calls.delete(id), { once: true })
    return () => binding.stream
  }
  select(input: unknown) {
    const { callId, profile, revision, slot } = command.parse(input)
    const entry = this.calls.get(callId)
    if (!entry || entry.revision !== revision) throw Error('Conflict')
    const stream = profile === 'L' ? undefined : this.create(profile, slot)
    entry.stop()
    entry.stream = stream
    return { revision: ++entry.revision, profile }
  }
  stop() {
    for (const entry of this.calls.values()) entry.stop()
    this.calls.clear()
  }
}

// Same Keychain identity as scripts/start-local.sh. Read only in Voice,
// after checking the pilot manifest. Never export to child environments.
function readXaiKeychain() {
  if (process.platform !== 'darwin') return undefined
  const entry = spawnSync(
    '/usr/bin/security',
    ['find-generic-password', '-s', 'local.golos.xai', '-a', 'voice-api', '-w'],
    { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'], timeout: 10000, maxBuffer: 4096, env: {} },
  )
  return entry.status === 0 ? entry.stdout.trim() : undefined
}

export function pilotXaiKey(
  enabled: boolean,
  configured: string | undefined,
  useKeychain: boolean,
  lookup = readXaiKeychain,
) {
  if (!enabled) return undefined
  const key = configured?.trim() || (useKeychain ? lookup()?.trim() : undefined)
  if (!key || /\s/.test(key)) throw Error('Missing pilot access')
  return key
}

export async function pilotOwner(directory: string, kind: 'api' | 'offline') {
  const stat = lstatSync(directory)
  if (
    !isAbsolute(directory) ||
    !stat.isDirectory() ||
    stat.uid !== process.getuid?.() ||
    (stat.mode & 0o777) !== 0o700
  )
    throw Error('Private pilot directory required')
  const config = manifest.parse(JSON.parse(readFileSync(join(directory, 'pilot.json'), 'utf8')))
  // Pin a conservative full-output bound for the registered tariff.
  const { G, X } = config.profiles
  if ((G && G.perRequest < 120000) || (X && X.perRequest < 15 * X.maxBytes))
    throw Error('Insufficient reserve')
  const groups = ['persea-course-pilot-writer-' + stat.dev + '-' + stat.ino]
  if (config.profiles.G || config.profiles.F) groups.push(quotaGroup('https://openrouter.ai'))
  if (config.profiles.X) groups.push(quotaGroup('https://api.x.ai'))
  const release = await claimTtsOwner({ kind, groups })
  let db: PilotLedger | undefined
  try {
    const ledger = (db = new PilotLedger(join(directory, 'cost.sqlite'), config.total, config.requests))
    const path = process.env.COURSES_TTS_CREDENTIALS
    const env = path ? parseEnv(readFileSync(path, 'utf8')) : process.env
    const xai = pilotXaiKey(Boolean(X), env.XAI_API_KEY, process.env.COURSES_TTS_XAI_KEYCHAIN === '1')
    const make = courseSpeech({ ...config, xai, openrouter: env.OPENROUTER_API_KEY }, ledger)
    const create = (code: Cloud, slot: string) => {
      if (!config.profiles[code]) throw Error('Disabled profile')
      let ordinal = 0
      return make(code, randomUUID(), () => ({ run: config.run, slot, ordinal: ordinal++ }))
    }
    const charge = (input: unknown) => {
      if (input && typeof input === 'object' && 'memoryNano' in input) {
        const receipt = z.strictObject({
          route: z.literal('memory'),
          slot: z.string().uuid(),
          memoryNano: z.number().int().nonnegative(),
        }).parse(input)
        ledger.memoryReceipt(config.run, receipt.slot, receipt.memoryNano)
        return { approved: true }
      }
      const { route, slot, bytes } = z
        .strictObject({
          route: z.enum(['grader', 'tutor', 'memory']),
          slot: z.string().uuid(),
          bytes: z.number().int().positive(),
        })
        .parse(input)
      const policy = config[route]
      if (!policy || policy.perRequest < 22000) throw Error('Unpriced model')
      const ticket = ledger.reserve({ run: config.run, slot, ordinal: 0 }, route, policy, bytes)
      ticket.dispatch()
      // A lost acknowledgement cannot release this reservation.
      ticket.unknown()
      return { approved: true }
    }
    return {
      create,
      charge,
      async close() {
        ledger.close()
        await release()
      },
    }
  } catch (error) {
    db?.close()
    await release()
    throw error
  }
}

export async function startPilot(directory: string) {
  const socket = join(directory, 'control.sock')
  const owner = await pilotOwner(directory, 'api')
  try {
    // The exclusive writer lease has already ruled out another live owner.
    if (existsSync(socket)) {
      if (!lstatSync(socket).isSocket()) throw Error('Invalid control path')
      unlinkSync(socket)
    }
    const calls = new PilotCalls(owner.create)
    const server = createServer((client) => {
      let line = ''
      client.setTimeout(2000, () => client.destroy())
      client.on('error', () => client.destroy())
      client.on('data', (chunk) => {
        line += chunk.toString()
        if (line.length > 512) return client.destroy()
        if (!line.includes('\n')) return
        client.pause()
        try {
          const data = JSON.parse(line)
          client.end(JSON.stringify(data.route ? owner.charge(data) : calls.select(data)) + '\n')
        } catch {
          client.end('{"error":"conflict"}\n')
        }
      })
    })
    server.maxConnections = 8
    server.listen(socket)
    await once(server, 'listening')
    chmodSync(socket, 0o600)
    return {
      calls,
      async close() {
        calls.stop()
        server.close()
        await owner.close()
      },
    }
  } catch (error) {
    await owner.close()
    throw error
  }
}
