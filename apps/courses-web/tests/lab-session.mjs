// Re-enter standalone browser tests under one disposable lab owner.
import { spawn } from 'node:child_process'
import { fileURLToPath } from 'node:url'

export async function ensureLabSession(script) {
  if (process.env.PERSEA_PYTEST_LAB_ROOT) return
  const root = fileURLToPath(new URL('../../../', import.meta.url))
  const child = spawn(root + '.venv/bin/python', [
    '-B', '-m', 'scripts.learning_lab.session', '--', process.execPath, fileURLToPath(script),
  ], { cwd: root, env: { ...process.env, PERSEA_SESSION_PARENT_PIPE: '1' },
    stdio: ['pipe', 'inherit', 'inherit'] })
  const status = await new Promise((resolve, reject) => {
    child.once('error', reject)
    child.once('exit', code => resolve(code ?? 1))
  })
  process.exit(status)
}
