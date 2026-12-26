import { createHash } from 'node:crypto'
import { execFileSync } from 'node:child_process'
import { readFileSync, realpathSync, statSync, lstatSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

type Row = { slot: string; subject: string; env: Record<string,string>; metadata: { version: string } }
const canonical = (x: unknown): string => {
  if (Array.isArray(x)) return '[' + x.map(canonical).join(',') + ']'
  if (x && typeof x === 'object') return '{' + Object.entries(x).sort(([a],[b]) => a < b ? -1 : a > b ? 1 : 0)
    .map(([k,v]) => JSON.stringify(k) + ':' + canonical(v)).join(',') + '}'
  return JSON.stringify(x)
}
const hash = (x: unknown) => createHash('sha256').update(canonical(x)).digest('hex')
export function matrixCampaign(env: NodeJS.ProcessEnv = process.env): 2 | 3 | undefined {
  const old = env.COURSES_MATRIX_APPROVED
  const tail = env.COURSES_MATRIX3_APPROVED
  const name = env.COURSES_DIALOGUE_CAMPAIGN
  const generation = env.COURSES_MATRIX3_GENERATION
  if ((old !== undefined && old !== '0' && old !== '1') || (tail !== undefined && tail !== '1') ||
      generation !== (name === 'matrix3' ? 'r1' : undefined) ||
      (old === '1') !== (name === 'matrix2') || (tail === '1') !== (name === 'matrix3') ||
      (tail === '1' && (old !== undefined || env.COURSES_QUALITY_TAIL !== undefined ||
        ['COURSES_QUALITY_APPROVED','COURSES_DIALOGUE_MODE','COURSES_VOICE_MEMORY_MODE',
          'COURSES_TTS_COMPARE_RESUME','COURSES_TTS_BUNDLE','COURSES_LATENCY_DRY'].some(k => env[k] === '1'))))
    throw Error('Conflicting matrix campaign')
  return tail === '1' ? 3 : old === '1' ? 2 : undefined
}
export function validateMatrixEnv(row: Row, env: NodeJS.ProcessEnv, revision: 2 | 3 = 2) {
  if (matrixCampaign(env) !== revision || env.PILOT_NEW_SUBJECT !== row.subject ||
      env.LATENCY_ARM !== row.metadata.version ||
      Object.entries(row.env).some(([k,v]) => env[k] !== v)) throw Error('Invalid matrix stimulus')
}
function privateJson(path: string) {
  const st = lstatSync(path)
  if (st.isSymbolicLink() || !st.isFile() || st.uid !== process.getuid?.() || (st.mode & 0o077))
    throw Error('Unsafe matrix file')
  return JSON.parse(readFileSync(path, 'utf8'))
}
export function verifyMatrixFixture(subject = process.env.PILOT_NEW_SUBJECT) {
  const revision = matrixCampaign()
  if (revision === 3) {
    const env = process.env
    const base = join(homedir(), '.local/share/persea-tts-pilot/ll5/matrix3-r1')
    if (env.COURSES_TTS_DIRECTORY !== base || !subject ||
        !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(subject) ||
        !/^(?:[0-9]|[1-9][0-9]*)$/.test(env.COURSES_MATRIX_BLOCK ?? '') ||
        !/^(?:[0-9]|[1-9][0-9]*)$/.test(env.COURSES_MATRIX_STAGE ?? '') ||
        !/^[0-9a-f]{64}$/.test(env.COURSES_MATRIX_APPROVAL_SHA ?? '') ||
        !/^(?:[1-9]|[12][0-9]|3[0-6])$/.test(env.LIVE_FIRST ?? ''))
      throw Error('Invalid Matrix3 scope')
    const slot = env['PILOT_SLOT_' + env.LIVE_FIRST!]
    if (!slot || !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(slot))
      throw Error('Invalid Matrix3 slot')
    const root = fileURLToPath(new URL('../../../', import.meta.url))
    // The shared Python guard verifies the pinned parent, source tree, seal,
    // active block and exclusive slot start. Never accept a browser-only claim.
    const guard = `
import json, os, sys
sys.path.insert(0, os.path.join(os.getcwd(), "scripts", "course-pilot"))
from latency_matrix_guard import tail_slot_scope
e = os.environ
row = tail_slot_scope(e["COURSES_TTS_DIRECTORY"], e["PILOT_SLOT_" + e["LIVE_FIRST"]],
    e["PILOT_NEW_SUBJECT"], e["LATENCY_ARM"], e["COURSES_ORIGIN"], e["COURSES_DSN"],
    claim=(int(e["COURSES_MATRIX_BLOCK"]), int(e["COURSES_MATRIX_STAGE"]), e["COURSES_MATRIX_APPROVAL_SHA"]))
print(json.dumps(row))
`
    let row: Row
    try {
      row = JSON.parse(execFileSync(join(root, '.venv/bin/python'), ['-B', '-c', guard], {
        cwd: root, env: { ...env, PYTHONPATH: root, PYTHONDONTWRITEBYTECODE: '1', PYTHONNOUSERSITE: '1' },
        encoding: 'utf8', stdio: 'pipe', timeout: 120000,
      }))
    } catch { throw Error('Invalid Matrix3 registration') }
    if (row.slot !== slot || row.subject !== subject) throw Error('Invalid Matrix3 binding')
    validateMatrixEnv(row, env, 3)
    return
  }
  if (revision !== 2) throw Error('Missing matrix approval')
  const base = join(homedir(), '.local/share/persea-tts-pilot/ll5/matrix2')
  const st = statSync(base)
  if (process.env.COURSES_TTS_DIRECTORY !== base || realpathSync(base) !== base ||
      st.uid !== process.getuid?.() || (st.mode & 0o777) !== 0o700) throw Error('Invalid matrix directory')
  const plan = privateJson(join(base, 'plan.json'))
  const manifest = privateJson(join(base, 'matrix-manifest.json'))
  const rows: Row[] = privateJson(join(base, 'matrix-slots.json'))
  const { sha, ...body } = plan
  if (plan.schema !== 2 || plan.campaign !== 'matrix2' || manifest.schema !== 2 ||
      process.env.COURSES_DIALOGUE_CAMPAIGN !== 'matrix2' || hash(body) !== sha || manifest.planSha !== sha || manifest.slotsSha !== hash(rows) ||
      plan.actionSha !== hash(rows) || rows.length !== 2016 ||
      new Set(rows.map(r => r.slot)).size !== 2016 || new Set(rows.map(r => r.subject)).size !== 2016)
    throw Error('Invalid matrix registration')
  const matches = rows.filter(r => r.subject === subject)
  if (matches.length !== 1) throw Error('Invalid matrix subject')
  validateMatrixEnv(matches[0], process.env)
}
