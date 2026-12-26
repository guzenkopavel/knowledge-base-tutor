import type { components, operations } from './schema.d.ts'
export type DTO = components['schemas']
export type Mutation = { csrf: string; key: string; version: number }
export class CoursesError extends Error {
  constructor(
    readonly code: string,
    readonly status = 0,
  ) {
    super(code)
  }
}

export function checkCapabilities(item: Pick<DTO['Course'], 'requiredCapabilities'>) {
  if (item.requiredCapabilities?.some((c) => !['text', 'request.v1'].includes(c))) {
    throw new CoursesError('capability_missing', 409)
  }
}

type Endpoint = keyof operations
type Payload<K extends Endpoint> = operations[K] extends {
  requestBody: { content: { 'application/json': infer B } }
}
  ? B
  : undefined
type Reply<K extends Endpoint> = operations[K]['responses'] extends {
  200: { content: { 'application/json': infer R } }
}
  ? R
  : void

const segment = (id: string) => {
  if (!id || id === '.' || id === '..') throw new CoursesError('invalid_input', 422)
  return encodeURIComponent(id)
}
const enrollment = (e: string) => '/enrollments/' + segment(e)

// Never retry writes implicitly. An uncertain write must first be looked up by key.
export class CoursesClient {
  retryAfter = 1
  private async call<K extends Endpoint>(
    path: string,
    body: Payload<K>,
    write?: Omit<Mutation, 'version'> & { version?: number },
    protocol?: 'course.v2',
  ): Promise<Reply<K>> {
    const headers = new Headers()
    if (protocol) headers.set('X-Course-Protocol', protocol)
    if (write) {
      headers.set('X-CSRF-Token', write.csrf)
      headers.set('Idempotency-Key', write.key)
      if (write.version !== undefined) headers.set('If-Match', '"' + write.version + '"')
    }
    if (body) headers.set('Content-Type', 'application/json')
    const res = await fetch('/v1/courses' + path, {
      method: body ? 'POST' : write ? 'DELETE' : 'GET',
      credentials: 'same-origin',
      redirect: 'error',
      cache: 'no-store',
      headers,
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(15000),
    })
    this.retryAfter = Math.max(1, Number(res.headers.get('Retry-After')) || 1)
    if (!res.ok) {
      const error = await res.json().catch(() => ({}))
      throw new CoursesError(error?.code || 'unavailable', res.status)
    }
    return res.status === 204 ? (undefined as Reply<K>) : res.json()
  }

  session() {
    return this.call<'session'>('/session', undefined)
  }
  login(token: string) {
    return this.call<'login'>('/session', { token })
  }
  logout(csrf: string) {
    return this.call<'logout'>('/session', undefined, { csrf, key: crypto.randomUUID() })
  }
  catalog() {
    return this.call<'catalog'>('/catalog', undefined)
  }
  material(id: string, source: string) {
    return this.call<'material'>('/editions/' + segment(id) + '/materials/' + segment(source), undefined)
  }
  enroll(data: DTO['Enroll'], write: Omit<Mutation, 'version'>) {
    return this.call<'enroll'>('/enrollments', data, write)
  }
  async enrollment(e: string) {
    const view = await this.call<'enrollment'>(enrollment(e), undefined)
    checkCapabilities(view)
    return view
  }
  progress(e: string, protocol?: 'course.v2') {
    return this.call<'progress'>(enrollment(e) + '/progress', undefined, undefined, protocol)
  }
  action(e: string, data: DTO['Action'], write: Mutation) {
    return this.call<'action'>(enrollment(e) + '/actions', data, write)
  }
  ack(e: string, d: string, data: DTO['Ack'], write: Mutation) {
    return this.call<'ack'>(enrollment(e) + '/deliveries/' + segment(d) + '/ack', data, write)
  }
  submit(e: string, a: string, data: DTO['Submission'], write: Mutation) {
    return this.call<'submit'>(enrollment(e) + '/attempts/' + segment(a) + '/submissions', data, write)
  }
  operation(id: string) {
    return this.call<'operation'>('/operations/' + segment(id), undefined)
  }
  lookup(key: string) {
    return this.call<'lookup'>('/operations/by-key/' + segment(key), undefined)
  }
}
export * from './learning.ts'
