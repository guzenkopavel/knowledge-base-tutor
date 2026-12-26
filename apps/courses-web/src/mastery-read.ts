import { learning, LearningFailure } from '@persea/courses-contracts'

// A binding can change while its public projection is being read. Retry
// reads briefly; writes and learner turns are never repeated here.
export async function readMastery(id: string) {
  const delays = [250, 750, 1500]
  for (let attempt = 0; ; attempt++) {
    try { return await learning('mastery', { id }) }
    catch (error) {
      if (!(error instanceof LearningFailure) || ![409, 503].includes(error.status) ||
          attempt >= delays.length) throw error
      await new Promise(resolve => setTimeout(resolve, delays[attempt]))
    }
  }
}
