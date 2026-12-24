import { execFileSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { join } from 'node:path'
import { reference } from './live-timing.ts'

const root = fileURLToPath(new URL('../../../', import.meta.url))

export const learner = () =>
  execFileSync(
    '.venv/bin/python',
    [
      '-c',
      `
from services.courses.http.auth import hashed
from services.courses.storage import connect, uid
import secrets
token = secrets.token_urlsafe(32)
with connect() as db:
 db.execute("INSERT INTO accounts(app_id,tenant_id,subject_id,grants,login_hash) VALUES ('a','demo',%s,%s,%s)",(uid(),["learn","review","transfer"],hashed(token)))
print(token)`,
    ],
    { cwd: root, encoding: 'utf8' },
  ).trim()

export function verifyBinding(enrollmentId: string) {
  execFileSync(
    '.venv/bin/python',
    [
      '-c',
      `
from services.courses.storage import connect
from os import environ
from sys import stdin
with connect() as db:
 row=db.execute("SELECT adapter FROM bindings WHERE eid=%s AND active",(stdin.read(),)).fetchone()
 assert row == (environ["COURSES_ENGINE"],)
`,
    ],
    { cwd: root, input: enrollmentId, stdio: 'pipe' },
  )
}

export function microphone(dir: string, hotel: boolean, delay = 1100, text?: string) {
  const speech = join(dir, 'voice.aiff')
  const path = join(dir, 'microphone.wav')
  const answer = text ?? (hotel ? 'Can I have two towels, please?' : 'Could I get a cup of tea, please?')
  execFileSync('say', ['-v', 'Samantha', '-r', '145', '-o', speech, answer], { timeout: 30000 })
  const args = ['-loglevel', 'error', '-i', speech, '-ar', '48000', '-ac', '1']
  const raw = execFileSync('ffmpeg', [...args, '-f', 's16le', 'pipe:1'])
  const wav = reference(new Int16Array(raw.buffer, raw.byteOffset, raw.length / 2))
  execFileSync(
    'ffmpeg',
    [
      '-loglevel',
      'error',
      '-f',
      's16le',
      '-ar',
      '48000',
      '-ac',
      '1',
      '-i',
      'pipe:0',
      '-af',
      `adelay=${delay}:all=1,apad=pad_dur=90`,
      path,
    ],
    { input: raw },
  )
  return { path, wav, raw }
}
