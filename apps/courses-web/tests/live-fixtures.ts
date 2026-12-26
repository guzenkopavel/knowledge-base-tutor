import { execFileSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { join, resolve } from 'node:path'
import { readFileSync, realpathSync, lstatSync } from 'node:fs'
import { homedir } from 'node:os'
import { reference } from './live-timing.ts'
import { matrixCampaign, verifyMatrixFixture } from './matrix-fixture.ts'

const root = fileURLToPath(new URL('../../../', import.meta.url))

// The browser must use the same explicitly selected, arm-bound campaign as
// the operator. A tail flag alone never selects a different directory.
export function qualityCampaign(arm:string | undefined, env:NodeJS.ProcessEnv = process.env) {
  const tail = env.COURSES_QUALITY_TAIL
  if (env.COURSES_QUALITY_APPROVED !== '1' || !['A','D'].includes(arm ?? '') ||
      (tail !== undefined && tail !== '1') || env.COURSES_MATRIX_APPROVED === '1' ||
      env.COURSES_VOICE_MEMORY_MODE === '1') throw Error('Invalid quality campaign')
  const name = tail === '1' ? 'quality2' : 'quality1'
  const campaign = env.COURSES_DIALOGUE_CAMPAIGN
  if ((name === 'quality2' || campaign !== undefined) && campaign !== name + '-' + arm)
    throw Error('Invalid quality arm')
  return name
}

// The latency pilot must never fall back to the platform companion config.
export function verifyLatencyFixture(subject = process.env.PILOT_NEW_SUBJECT) {
  const arm = process.env.LATENCY_ARM
  const matrix = matrixCampaign()
  if (!arm) {
    if (matrix || process.env.COURSES_QUALITY_APPROVED === '1' ||
        process.env.COURSES_QUALITY_TAIL !== undefined) throw Error('Missing pilot arm')
    return
  }
  if (matrix) verifyMatrixFixture(subject)
  const quality = process.env.COURSES_QUALITY_APPROVED === '1'
  if (!quality && process.env.COURSES_QUALITY_TAIL !== undefined) throw Error('Unexpected quality tail')
  const base = join(homedir(), '.local/share/persea-tts-pilot/ll5',
    quality ? qualityCampaign(arm) : matrix === 3 ? 'matrix3-r1' : matrix === 2 ? 'matrix2' :
      process.env.COURSES_TTS_COMPARE === '1' ? (process.env.COURSES_TTS_BUNDLE === '1' ? 'block5' : process.env.COURSES_TTS_COMPARE_RESUME === '1' ? 'block4-resume' : 'block4') :
      process.env.COURSES_LATENCY_DIAG === '1' ? 'block3' :
      process.env.COURSES_LATENCY_DRY === '1' ? (process.env.COURSES_LATENCY_DRY_DIR === 'dry2' ? 'dry2' : 'dry1') : 'block1')
  const config = join(base, 'memory', arm === 'A' ? 'client-A.json' : arm === 'C' ? 'client-C.json' : 'client.json')
  if ((process.env.COURSES_TTS_BUNDLE === '1' && (process.env.COURSES_TTS_COMPARE !== '1' ||
       process.env.COURSES_TTS_COMPARE_RESUME === '1' || process.env.COURSE_PILOT_ASR !== 'turbo')) ||
      (process.env.COURSES_TTS_COMPARE === '1' &&
       (process.env.COURSES_LATENCY_DIAG !== '1' || process.env.COURSES_DIAGNOSTIC_APPROVED !== '1' || !['A','D'].includes(arm))) ||
      !['A','B','C','D'].includes(arm) || process.env.COURSES_TTS_ISOLATED !== '1' ||
      process.env.COURSES_TTS_DIRECTORY !== base || !process.env.COURSES_COMPANION_CONFIG ||
      resolve(process.env.COURSES_COMPANION_CONFIG) !== config ||
      realpathSync(process.env.COURSES_COMPANION_CONFIG) !== config ||
      !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(subject || ''))
    throw Error('Invalid latency fixture scope')
  const cfg = JSON.parse(readFileSync(config, 'utf8')).a
  const expected = arm === 'A' ? '19742' : arm === 'C' ? '19946' : '19942'
  if (!cfg || cfg.tenant !== 'demo' || cfg.memory !== 'http://127.0.0.1:' + expected ||
      cfg.agent !== 'http://127.0.0.1:19944' || cfg.operator !== 'http://127.0.0.1:19945')
    throw Error('Invalid latency companion endpoints')
}

// Seed only user turns, via the owner API in a separate personal session.
// Neither measured version receives an expected answer or previous model reply.
type Execute = (file: string, args: string[], options: {
  cwd: string; encoding: 'utf8'; input: string; stdio: 'pipe'; env: NodeJS.ProcessEnv
}) => string

export const learner = (context: string[] = [], subject?: string,
  execute: Execute = (file, args, options) => execFileSync(file, args, options)) => {
  verifyLatencyFixture(subject)
  return execute(
    '.venv/bin/python',
    [
      '-c',
      `
from services.courses.http.auth import hashed
from services.courses.storage import connect, uid
import json, secrets, sys
subject = uid()
from os import environ
if environ.get('PILOT_NEW_SUBJECT') and environ.get('COURSES_TTS_ISOLATED') == '1':
 from uuid import UUID
 subject = str(UUID(environ['PILOT_NEW_SUBJECT']))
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
    { cwd: root, encoding: 'utf8', input: JSON.stringify(context), stdio: 'pipe',
      env: subject ? { ...process.env, PILOT_NEW_SUBJECT: subject } : process.env },
  ).trim()
}

export function verifyBinding(enrollmentId: string, subject?: string) {
  verifyLatencyFixture(subject)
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

export function matrixToken() {
  verifyLatencyFixture()
  const subject = process.env.PILOT_NEW_SUBJECT!
  const path = join(process.env.COURSES_TTS_DIRECTORY!, 'credentials', subject + '.token')
  const st = lstatSync(path)
  if (st.isSymbolicLink() || !st.isFile() || st.uid !== process.getuid?.() || (st.mode & 0o077)) throw Error('Unsafe matrix token')
  return readFileSync(path, 'utf8').trim()
}
