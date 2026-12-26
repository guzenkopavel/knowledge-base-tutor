import type { Call, Lesson } from './lesson-api'

type Channel = { connect(ticket: Call): Promise<void>; close(): void }
type Scope = Pick<Lesson, 'scopeRev' | 'modeRev' | 'generation' | 'lessonId'>

// This object owns only the speculative connection. Once transferred to the
// caller, the regular call lifecycle owns it, including subsequent replays.
export class PreparedCall<T extends Channel> {
  private controller = new AbortController()
  private ready: Promise<boolean>
  private taken = false
  private timer?: ReturnType<typeof setTimeout>
  private disposed = false
  private channel?: T
  private expires = 0
  constructor(
    readonly intention: AbortSignal,
    private scope: Scope,
    ticket: (signal: AbortSignal) => Promise<Call>,
    make: (lost: () => void) => T,
  ) {
    intention.addEventListener('abort', this.cancel, { once: true })
    if (intention.aborted) this.cancel()
    // Let the owner install the pending object before any transport callback.
    this.ready = Promise.resolve().then(async () => {
      if (this.disposed) return false
      const grant = await ticket(this.controller.signal)
      if (this.disposed) return false
      const expires = Date.parse(grant.expiresAt)
      if (!Number.isFinite(expires) || expires <= Date.now() ||
          new URL(grant.url).pathname !== '/course.v2') throw Error('Invalid preparation')
      this.expires = expires
      this.channel = make(this.cancel)
      await this.channel.connect(grant)
      return !this.disposed
    }).catch(() => {
      this.cancel()
      return false
    })
    if (!this.disposed) this.timer = setTimeout(this.cancel, 60000)
  }

  private detach() {
    clearTimeout(this.timer)
    this.intention.removeEventListener('abort', this.cancel)
    this.disposed = true
  }
  cancel = () => {
    if (this.disposed) return
    this.detach()
    this.controller.abort()
    this.channel?.close()
    this.channel = undefined
  }
  matches(selected: Scope | undefined) {
    return !!selected && selected.scopeRev === this.scope.scopeRev &&
      selected.modeRev === this.scope.modeRev && selected.generation === this.scope.generation &&
      selected.lessonId === this.scope.lessonId
  }
  async take(current: () => Scope | undefined) {
    if (this.taken) return
    this.taken = true
    const ok = await this.ready
    const selected = current()
    if (!ok || this.disposed || Date.now() >= this.expires || !this.matches(selected)) {
      this.cancel()
      return
    }
    this.detach()
    return this.channel
  }
}
