export type SetupPhase = 'initial' | 'hotel_prepare' | 'controls'
export type SetupEvidence = {
  durations: Partial<Record<SetupPhase, number>>
  failure?: { phase: SetupPhase; kind: 'timeout' | 'error' }
}

export async function setupStep(
  proof: SetupEvidence, phase: SetupPhase, run: () => Promise<void>,
  clock: () => number = () => performance.now(),
) {
  const started = clock()
  try { await run() }
  catch (error) {
    proof.failure = { phase, kind: error instanceof Error && error.name === 'TimeoutError' ? 'timeout' : 'error' }
    throw error
  } finally { proof.durations[phase] = Math.round(clock() - started) }
}
