import type { DTO } from '@persea/courses-contracts'

type Scope = Pick<DTO['LessonSession'], 'scopeRev' | 'generation' | 'modeRev'>
export type Origin = 'voice' | 'answer' | 'message' | 'help'
export const delayed = (received: number, now: number) => now - received >= 4000

// One instance per mounted enrollment. Never reconstruct a speech intent from server history.
export class LiveSession {
  private controller = new AbortController()
  private origin?: { type: Origin; scope: Scope; enabled: boolean; source?: string }
  private claimed = new Set<string>()
  enabled = false
  scope?: Scope
  stop?: () => void
  replay?: (attempt: DTO['Attempt']) => void
  beginHelp() {
    this.stop?.()
    if (this.scope) this.begin('help', this.scope)
  }
  asHelp() {
    if (this.origin) this.origin.type = 'help'
  }
  get helpSource() {
    return this.origin?.type === 'help' ? this.origin.source : undefined
  }
  get signal() { return this.controller.signal }
  cancel() {
    this.controller.abort()
    this.controller = new AbortController()
    this.origin = undefined
  }
  toggle(value: boolean) {
    this.enabled = value
    if (!value) this.cancel()
  }
  begin(type: Origin, { scopeRev, generation, modeRev }: Scope) {
    this.cancel()
    this.origin = { type, scope: { scopeRev, generation, modeRev }, enabled: this.enabled }
    return this.signal
  }
  bind(source: string, signal: AbortSignal) {
    if (this.origin && signal === this.signal && !this.origin.source) this.origin.source = source
  }
  claim(source: string, revision: string | number, scope: Scope) {
    const o = this.origin
    if (!o?.enabled || !this.enabled || source !== o.source ||
        o.scope.scopeRev !== scope.scopeRev || o.scope.generation !== scope.generation ||
        o.scope.modeRev !== scope.modeRev) return false
    const key = JSON.stringify([source, revision])
    if (this.claimed.has(key)) return false
    this.claimed.add(key)
    this.origin = undefined
    return true
  }
}
