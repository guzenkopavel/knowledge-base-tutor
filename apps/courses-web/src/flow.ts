import { CoursesClient, CoursesError, type DTO, type Mutation } from '@persea/courses-contracts'

export const api = new CoursesClient()
export const wait = () => new Promise<void>((resolve) => setTimeout(resolve, api.retryAfter * 1000))
export const retryable = (e: unknown) =>
  !(e instanceof CoursesError) || [429, 408, 0].includes(e.status) || e.status >= 500

export function verifySession(expected: string, current: string) {
  if (current !== expected) throw new CoursesError('session_expired', 401)
}

// Only the opaque lookup key survives a reload. Keep the original payload in memory.
export async function send(
  api: CoursesClient,
  write: Mutation,
  run: (m: Mutation) => Promise<DTO['Operation']>,
  uncertain: () => Promise<void>,
) {
  try {
    return await run(write)
  } catch (e) {
    if (!retryable(e)) throw e
    await uncertain()
    try {
      return await api.lookup(write.key)
    } catch (lookup) {
      if (!(lookup instanceof CoursesError && lookup.status === 404)) throw lookup
      return await run(write)
    }
  }
}

export function message(error: unknown) {
  if (!(error instanceof CoursesError))
    return 'Нет связи с сервером. Проверьте подключение и обновите состояние.'
  switch (error.code) {
    case 'stale_version':
    case 'active_attempt':
      return 'Занятие изменилось в другой вкладке. Проверьте текущее задание.'
    case 'session_expired':
      return 'Войдите ещё раз. Проверьте ключ доступа.'
    case 'capability_missing':
      return 'Для этого курса нужно обновить приложение.'
    case 'invalid_input':
      return 'Не удалось принять данные. Проверьте ввод.'
    case 'action_denied':
      return 'Это действие недоступно.'
    default:
      return 'Действие пока недоступно. Обновите состояние занятия.'
  }
}

export function canAnswer(view: DTO['Enrollment']) {
  return (
    !!view.current?.shown && !view.paused && !view.pendingOperation && view.allowedActions.includes('answer')
  )
}


// A worker can commit between GETs. Publish only a matching pair. During
// rollout an old server has no version, so fence its progress with another GET.
export async function readLessonState(
  client: Pick<CoursesClient, 'enrollment' | 'progress'>, id: string, signal: AbortSignal,
) {
  for (let attempt = 0; attempt < 4; attempt++) {
    signal.throwIfAborted()
    const [next, progress] = await Promise.all([client.enrollment(id), client.progress(id, 'course.v2')])
    if (next.version === progress.version) return { next, progress }
    if (progress.version === undefined) {
      const prior = await client.progress(id, 'course.v2')
      const after = await client.enrollment(id)
      if (next.version === after.version && (prior.version === undefined || prior.version === after.version))
        return { next: after, progress: prior }
    }
  }
  throw new CoursesError('stale_version', 412)
}
