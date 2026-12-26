import { CoursesError, type DTO, type Mutation } from '@persea/courses-contracts'

export type Lesson = DTO['LessonSession']
export type Mode = Lesson['mode']
export type MemoryState = Lesson['memoryState']
export type Call = DTO['CallTicket']
export type Reply = DTO['MessageReply']
export type Settings = Omit<DTO['LessonSettings'], 'scopeRev'>
export type Resolution = DTO['Resolution']

function segment(value: string) {
  if (!value || value === '.' || value === '..') throw new CoursesError('invalid_input', 422)
  return encodeURIComponent(value)
}

export function lessonApi(enrollmentId: string) {
  const base = '/v1/courses/enrollments/' + segment(enrollmentId)
  async function request<T>(path: string, body?: unknown, write?: Mutation, cancel?: AbortSignal): Promise<T> {
    const response = await fetch(base + path, {
      method: write ? (path === '/lesson/mode' ? 'PUT' : 'POST') : 'GET',
      credentials: 'same-origin',
      cache: 'no-store',
      redirect: 'error',
      headers: write && {
        'Content-Type': 'application/json',
        'If-Match': '"' + write.version + '"',
        'X-CSRF-Token': write.csrf,
        'Idempotency-Key': write.key,
      },
      signal: cancel ? AbortSignal.any([cancel, AbortSignal.timeout(15000)])
        : AbortSignal.timeout(path === '/lesson/messages' ? 60000 : 15000),
      body: JSON.stringify(body),
    })
    if (!response.ok) {
      const issue = await response.json().catch(() => ({}))
      throw new CoursesError(issue?.code || 'unavailable', response.status)
    }
    return response.json()
  }
  return {
    capabilities: () => request<DTO['LiveCapabilities']>('/lesson/live-capabilities'),
    feedback: (body: DTO['FeedbackRequest'], write: Mutation) =>
      request<DTO['FeedbackDelivery']>('/lesson/feedback-deliveries', body, write),
    prepareLiveCall: ({ lessonId, generation, modeRev, scopeRev }: Lesson, write: Mutation, signal: AbortSignal) =>
      request<Call>('/lesson/live-call-preparations',
        { lessonId, generation, modeRev, scopeRev, protocol: 'course.v2' } satisfies DTO['LiveCall'], write, signal),
    openLive: ({ lessonId, generation, modeRev, scopeRev }: Lesson, write: Mutation) =>
      request<Call>('/lesson/live-calls', { lessonId, generation, modeRev, scopeRev, protocol: 'course.v2' }, write),
    read: () => request<Lesson>('/lesson'),
    turn: (turnId: string) => request<DTO['TurnState']>('/lesson/turns/' + segment(turnId)),
    setMode: (mode: Mode, write: Mutation) => request<DTO['ModeReceipt']>('/lesson/mode', { mode }, write),
    settings: (settings: Settings, scopeRev: string, write: Mutation) =>
      request<Lesson>('/lesson/settings', { ...settings, scopeRev }, write),
    open: ({ lessonId, generation, modeRev, scopeRev }: Lesson, write: Mutation) =>
      request<Call>('/lesson/calls', { lessonId, generation, modeRev, scopeRev }, write),
    resolve: (turnId: string, resolution: Resolution, write: Mutation) =>
      request<DTO['TurnReceipt']>('/lesson/turns/' + segment(turnId) + '/resolve', resolution, write),
    message: (text: string, modality: 'text' | 'speech', scopeRev: string, write: Mutation) =>
      request<Reply>('/lesson/messages', { text, modality, scopeRev }, write),
    shown: ({ messageId, contentRev, digest }: Reply, write: Mutation) =>
      request<DTO['ShownReceipt']>(
        '/lesson/messages/' + segment(messageId) + '/shown',
        { contentRev, digest },
        write,
      ),
    review: (review: DTO['Review'], write: Mutation) => request<DTO['Operation']>('/reviews', review, write),
  }
}

export async function waitOperation(id: string, after: string | undefined, signal: AbortSignal) {
  const query = after ? '?after=' + encodeURIComponent(after) : ''
  const response = await fetch('/v1/courses/operations/' + segment(id) + '/wait' + query, {
    credentials: 'same-origin',
    cache: 'no-store',
    redirect: 'error',
    signal: AbortSignal.any([signal, AbortSignal.timeout(5000)]),
  })
  if (response.status === 204) return undefined
  if (!response.ok) throw new CoursesError('unavailable', response.status)
  const snapshot: DTO['OperationSnapshot'] = await response.json()
  if (!snapshot.cursor || snapshot.operation?.operationId !== id)
    throw new CoursesError('invalid_input', 422)
  return snapshot
}
