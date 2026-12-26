/** Offline calibration. Only the pre-registered artificial A1 corpus. */
import { createHash, randomUUID } from 'node:crypto'
import { readFileSync, writeFileSync, mkdirSync, appendFileSync } from 'node:fs'
import { join } from 'node:path'
import { pilotOwner } from '../../services/voice-api/src/providers/course-pilot.ts'
import { CoursePcm } from '../../services/voice-api/src/providers/course-pcm.ts'
import { warmVoice } from '../../services/voice-api/src/providers/course-warm.ts'
import { spokenPhrases } from '../../services/voice-api/src/course-live.ts'

const base = process.env.COURSES_TTS_DIRECTORY!
const source = readFileSync(
  'KnowledgeBase/SDD/changes/persea-courses-multi-provider-tts/inputs/acceptance.md',
  'utf8',
)
if (
  createHash('sha256').update(source).digest('hex') !==
  '51a88681250c1decbd6f93bc17bc733744275b6a8bcfab004247ae9e58e6e44a'
)
  throw Error('Review changed calibration inputs')
const rows = [...source.matchAll(/^\| (\d\d) \| ([^|]+?) \|/gm)]
const [phase, profiles] = process.argv.slice(2)
if (
  !['first', 'remaining'].includes(phase) ||
  !/^([LGXF]){1,4}$/.test(profiles) ||
  new Set(profiles).size !== profiles.length
)
  throw Error('Specify first or remaining, and unique profile codes')
const dir = join(base, 'corpus')
mkdirSync(dir, { mode: 0o700, recursive: true })
const index = join(dir, 'index.jsonl')
const owner = await pilotOwner(base, 'offline')
const warm = warmVoice('.venv/bin/course-synth')
try {
  for (const pass of [1, 2])
    for (const [, row, text] of rows) {
      if ((pass === 1 && Number(row) <= 6) !== (phase === 'first')) continue
      for (const code of profiles) {
        const slot = randomUUID()
        const key = [row, pass, code].join('-')
        writeFileSync(join(dir, key + '.started'), slot, { flag: 'wx', mode: 0o600 })
        const chunks: Buffer[] = []
        const start = performance.now()
        let first: number | undefined
        const rates: number[] = []
        const signal = AbortSignal.timeout(60000)
        const stream = code === 'L' ? undefined : owner.create(code as 'G' | 'F' | 'X', slot)
        try {
          for (const part of spokenPhrases(text)) {
            if (!part.text.trim()) continue
            const sink = new CoursePcm(async (pcm) => {
              first ??= performance.now() - start
              chunks.push(pcm)
            })
            const language = /\p{Script=Cyrillic}/u.test(part.text) ? 'ru' : 'en'
            if (stream)
              await stream({
                text: part.text,
                language,
                signal,
                authorize: async () => signal.throwIfAborted(),
                onAudio: async (chunk) => {
                  if (!rates.includes(chunk.sampleRate)) rates.push(chunk.sampleRate)
                  await sink.write(Buffer.from(chunk.pcm, 'base64'), chunk.sampleRate)
                },
              })
            else await sink.write(await warm.synthesize(part.text, language, signal), 24000)
            await sink.finish()
          }
          const pcm = Buffer.concat(chunks)
          writeFileSync(join(dir, slot + '.pcm'), pcm, { flag: 'wx', mode: 0o600 })
          appendFileSync(
            index,
            JSON.stringify({
              row,
              pass,
              code,
              slot,
              rates,
              first,
              elapsed: performance.now() - start,
              samples: pcm.length / 2,
              status: 'ok',
            }) + '\n',
            { mode: 0o600 },
          )
          console.log(row, pass, code, 'ok')
        } catch {
          appendFileSync(index, JSON.stringify({ row, pass, code, slot, status: 'failed' }) + '\n', {
            mode: 0o600,
          })
          throw Error('Calibration stopped on failed sample')
        }
      }
    }
} finally {
  warm.close()
  await owner.close()
}
