// Frozen initial consumer. Keep independent of generated declarations.
export function readV1(view: {
  enrollmentId: string
  version: number
  requiredCapabilities?: string[] | null
  current?: { prompt: string; shown: boolean } | null
  allowedActions: string[]
}) {
  if (view.requiredCapabilities?.some((c) => !['text', 'request.v1'].includes(c)))
    throw new Error('capability_missing')
  return {
    id: view.enrollmentId,
    version: view.version,
    prompt: view.current?.prompt,
    canAnswer: !!view.current?.shown && view.allowedActions.includes('answer'),
  }
}
