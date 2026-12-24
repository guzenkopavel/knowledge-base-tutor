import { spawn } from 'node:child_process'
import { createInterface } from 'node:readline'
import type { courseLocal } from './course-local.ts'

// Serialize the one local synthesizer. A cancelled job never leaves a response
// for another caller. Discard the whole pipe on cancellation or framing errors.
function start(binary: string) {
  const child = spawn(binary, [], { stdio: ['pipe', 'pipe', 'ignore'], env: { PATH: '/usr/bin:/bin' } })
  const lines = createInterface({ input: child.stdout })
  let pending: ((line?: string) => void) | undefined
  let closed = false
  const stop = () => {
    if (closed) return
    closed = true
    child.kill('SIGKILL')
    pending?.()
  }
  child.on('error', stop)
  child.on('exit', stop)
  child.stdin.on('error', stop)
  child.stdout.on('error', stop)
  lines.on('error', stop)
  lines.on('line', line => pending ? pending(line) : stop())
  return {
    stop,
    available: () => !closed,
    run(input: string, signal: AbortSignal) {
      signal.throwIfAborted()
      return new Promise<Buffer>((resolve, reject) => {
        const timer = setTimeout(stop, 20000)
        signal.addEventListener('abort', stop, { once: true })
        pending = line => {
          pending = undefined
          clearTimeout(timer)
          signal.removeEventListener('abort', stop)
          const data = line ? Buffer.from(line, 'base64') : undefined
          if (data && data.length && !(data.length % 2) && !signal.aborted) resolve(data)
          else {
            stop()
            reject(new Error('Speech synthesis unavailable'))
          }
        }
        child.stdin.write(input + '\n')
      })
    },
  }
}

export function warmVoice(binary: string) {
  let worker: ReturnType<typeof start> | undefined
  let queue = Promise.resolve()
  let size = 0
  let stopped = false
  const synthesize: typeof courseLocal = async (text, voice, signal) => {
    signal.throwIfAborted()
    if (stopped || size >= 16) throw new Error('Speech synthesis unavailable')
    size++
    const job = queue.then(() => {
      signal.throwIfAborted()
      if (stopped) throw new Error('Speech synthesis stopped')
      if (!worker?.available()) worker = start(binary)
      const ru = voice === 'ru' || (voice === 'auto' && /\p{Script=Cyrillic}/u.test(text))
      return worker.run(JSON.stringify({ ru, text: text.replace(/[\[\]]/gu, ' ') }), signal)
    }).finally(() => { size-- })
    queue = job.then(() => {}, () => {})
    return job
  }
  return { synthesize, close: () => { stopped = true; worker?.stop() } }
}
