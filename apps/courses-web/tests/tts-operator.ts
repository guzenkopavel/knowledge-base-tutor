import { createConnection } from 'node:net'
import { join } from 'node:path'
import { randomUUID } from 'node:crypto'
import type { Page } from 'playwright'
import { latencyEndpoint } from './live-latency.ts'

// A trusted local test runner holds ready until the server confirms the
// binding. No operator messages, credentials or profile fields enter the UI.
export async function bindTts(
  page: Page,
  index: number,
  observe?: {
    received: (frame: string | Buffer) => void
    disconnectAt?: (frame: string | Buffer) => boolean
    connected?: (drop: () => Promise<void>) => void
    sent: (frame: string | Buffer) => void
  },
  trace?: (raw: string | Buffer, direction: 'in' | 'out') => void,
) {
  const profile = process.env.PILOT_VOICE
  if (!profile) return undefined
  let acknowledged = 0
  let failed = false
  const directory = process.env.COURSES_TTS_DIRECTORY
  if (!directory || process.env.COURSES_TTS_ISOLATED !== '1' || !/^[LGXF]$/.test(profile))
    throw Error('Missing pilot isolation')
  const slot = process.env['PILOT_SLOT_' + index] ?? randomUUID()
  let lastSlot = slot
  await page.routeWebSocket(latencyEndpoint()?.voice ?? 'ws://127.0.0.1:18862/course.v2', (socket) => {
    let bound = false
    const server = socket.connectToServer()
    observe?.connected?.(async () => {
      await Promise.all([socket.close({ code: 1011 }), server.close({ code: 1011 })])
    })
    // The multi-turn credit audit observes each call separately, including
    // reconnects after a lesson change. A slot must never reuse its ordinal.
    const callSlot = observe ? randomUUID() : slot
    if (observe || trace)
      socket.onMessage((raw) => {
        trace?.(raw, 'out')
        observe?.sent(raw)
        server.send(raw)
      })
    server.onMessage(async (raw) => {
      try {
        trace?.(raw, 'in')
        const event = JSON.parse(raw.toString())
        if (event.type === 'course.v2.ready') {
          if (bound) throw Error('Call replaced')
          bound = true
          await selectVoice(directory, event.callId, callSlot, 0, profile)
          acknowledged++
          lastSlot = callSlot
        }
        if (observe?.disconnectAt?.(raw)) {
          await Promise.all([socket.close({ code: 1011 }), server.close({ code: 1011 })])
          return
        }
        observe?.received(raw)
        socket.send(raw)
      } catch {
        failed = true
        await socket.close({ code: 1011 })
        await server.close()
      }
    })
  })
  return () => (!failed && acknowledged ? { profile, slot: lastSlot } : undefined)
}

export async function selectVoice(
  directory: string,
  callId: string,
  callSlot: string,
  revision: number,
  profile: string,
) {
  await new Promise<void>((resolve, reject) => {
    const client = createConnection(join(directory, 'control.sock'), () => {
      client.write(JSON.stringify({ callId, slot: callSlot, revision, profile }) + '\n')
    })
    client.setTimeout(2000, () => client.destroy(Error('Control timeout')))
    let response = ''
    client.on('data', (chunk) => {
      response += chunk
    })
    client.once('error', reject)
    client.once('end', () => {
      try {
        const ack = JSON.parse(response)
        if (ack.revision !== revision + 1 || ack.profile !== profile) throw Error('Profile unavailable')
        resolve()
      } catch (error) {
        reject(error)
      }
    })
  })
}
