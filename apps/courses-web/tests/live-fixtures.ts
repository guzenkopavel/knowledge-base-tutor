import { execFileSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { join } from 'node:path'
import { reference } from './live-timing.ts'

const root = fileURLToPath(new URL('../../../', import.meta.url))

// Seed only user turns, via the owner API in a separate personal session.
// Neither measured version receives an expected answer or previous model reply.
export const learner = (context: string[] = []) =>
  execFileSync(
    '.venv/bin/python',
    [
      '-c',
      `
from services.courses.http.auth import hashed
from services.courses.storage import connect, uid
import json, secrets, sys
subject = uid()
turns = json.load(sys.stdin)
if turns:
 from datetime import datetime, UTC
 from services.courses.companion_client import Companion
 contact = Companion("a", "demo", subject, "tutor", None, uid())
 for text in turns:
  contact.write(uid(), uid(), "user", text, datetime.now(UTC).isoformat())
token = secrets.token_urlsafe(32)
with connect() as db:
 db.execute("INSERT INTO accounts(app_id,tenant_id,subject_id,grants,login_hash) VALUES ('a','demo',%s,%s,%s)",(subject,["learn","review","transfer"],hashed(token)))
print(token)`,
    ],
    { cwd: root, encoding: 'utf8', input: JSON.stringify(context), stdio: 'pipe' },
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
