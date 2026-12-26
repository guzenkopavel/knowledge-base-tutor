import type { components, operations } from './schema.v2.d.ts'

export type LearningDTO = components['schemas']
type Write = { csrf: string; key: string; version: number }
type Endpoint = keyof operations
type Input<K extends Endpoint> = operations[K] extends {
  requestBody: { content: { 'application/json': infer B } }
} ? [body: B, write: Write] : []
type Output<K extends Endpoint> = operations[K]['responses'][200]['content']['application/json']

export class LearningFailure extends Error {
  constructor(readonly code: string, readonly status: number, readonly key?: string) {
    super(code)
  }
}

const path = {
  schoolOptions: '/school-options/{territory}/{year}/{subject}',
  intentCreate: '/intents', intentVoiceInit: '/intents/voice-init', intentView: '/intents/{id}', intentTurn: '/intents/{id}/turns',
  intentPreview: '/intents/{id}/previews', intentPreviewView: '/intents/{id}/previews/{previewId}',
  intentSelect: '/intents/{id}/select', intentSelection: '/intents/{id}/selection',
  intentVoiceCall: '/intents/{id}/voice-call', intentVoiceDraft: '/intents/{id}/voice-draft',
  masteryVoiceCall: '/enrollments/{id}/mastery/voice-call', masteryVoiceDraft: '/enrollments/{id}/mastery/voice-draft',
  changePropose: '/enrollments/{id}/changes', changeList: '/enrollments/{id}/changes',
  changeDecide: '/enrollments/{id}/changes/{changeId}/decision',
  records:'/records',confirmReview:'/enrollments/{id}/confirm-review',
  shelf:'/shelf', readAgain:'/shelf/{id}/{placement}/{offset}', preferences:'/preferences', configure:'/preferences',
  voiceCall:'/enrollments/{id}/voice', voiceDraft:'/enrollments/{id}/voice',
  capabilities: '/capabilities', catalog: '/catalog', preview: '/previews',
  draftReport: '/previews/{id}', retryDraft: '/previews/{id}/retry', publish: '/publications', enroll: '/enrollments',
  operation: '/operations/{key}', lesson: '/enrollments/{id}/lesson',
  mastery: '/enrollments/{id}/mastery', masteryTurn: '/enrollments/{id}/mastery/turn',
  masteryObserve: '/enrollments/{id}/mastery/observe', masteryDraft: '/enrollments/{id}/mastery/draft',
  masteryTrainingConsent: '/enrollments/{id}/mastery/training-consent',
  masteryPresentationControl: '/enrollments/{id}/mastery/presentations/control',
  masteryPresentationObserve: '/enrollments/{id}/mastery/presentations/observe',
  masteryPresentationConsent: '/enrollments/{id}/mastery/presentations/consent',
  masteryRecover: '/enrollments/{id}/mastery/recover',
  masteryTransfers: '/enrollments/{id}/mastery/transfers',
  masteryTransferPrepare: '/enrollments/{id}/mastery/transfers',
  masteryTransferView: '/enrollments/{id}/mastery/transfers/{transferId}',
  masteryTransferMove: '/enrollments/{id}/mastery/transfers/{transferId}/move',
  lessonSpaceOpen: '/enrollments/{id}/mastery/lesson-spaces',
  lessonSpaceView: '/enrollments/{id}/mastery/lesson-spaces/{spaceId}',
  lessonSpaceChange: '/enrollments/{id}/mastery/lesson-spaces/{spaceId}/change',
  lessonSpaceObserve: '/enrollments/{id}/mastery/lesson-spaces/{spaceId}/observe',
  lessonSpaceWork: '/enrollments/{id}/mastery/lesson-spaces/{spaceId}/work',
  lessonSpaceSubmit: '/enrollments/{id}/mastery/lesson-spaces/{spaceId}/submit',
  lessonMeetingView: '/enrollments/{id}/mastery/meeting',
  lessonMeetingClose: '/enrollments/{id}/mastery/meeting/close',
  lessonMeetingResume: '/enrollments/{id}/mastery/meeting/resume',
  lessonMeetingChangeTeacher: '/enrollments/{id}/mastery/meeting/change-teacher',
  meetingReviews: '/enrollments/{id}/meetings',
  meetingReview: '/enrollments/{id}/meetings/{meetingId}/review',
  meetingReviewRetry: '/enrollments/{id}/meetings/{meetingId}/review/retry',
  explanationReports: '/enrollments/{id}/explanation-reports',
  explanationReport: '/enrollments/{id}/explanation-reports',
  explanationReviews: '/explanation-reviews',
  explanationResolve: '/explanation-reviews/{reportId}/resolve',
  material: '/enrollments/{id}/materials/{materialId}/{offset}',
  note:'/enrollments/{id}/notes', share:'/enrollments/{id}/selection',
  edit:'/enrollments/{id}/edits/{editId}', declineEdit:'/enrollments/{id}/edits/{editId}/decline',
  act: '/enrollments/{id}/actions', save: '/enrollments/{id}/drafts',
  submit: '/enrollments/{id}/submissions', appeal: '/enrollments/{id}/appeals',
  review: '/enrollments/{id}/reviews', portfolio: '/enrollments/{id}/portfolio',
  progress: '/progress', plan: '/plan', schedule: '/plan',
} satisfies Record<Endpoint, string>

export async function learning<K extends Endpoint>(
  endpoint: K, params: Record<string, string>, ...input: Input<K>
): Promise<Output<K>> {
  const [body, write] = input
  const route = path[endpoint].replace(/\{(\w+)\}/g, (_, name: string) => {
    const value = params[name]
    if (!value || value === '.' || value === '..') throw new LearningFailure('invalid_input',422)
    return encodeURIComponent(value)
  })
  const headers = new Headers()
  if (write) {
    headers.set('X-CSRF-Token',write.csrf)
    headers.set('Idempotency-Key',write.key)
    headers.set('If-Match','"' + write.version + '"')
    headers.set('Content-Type','application/json')
  }
  try {
    const response = await fetch('/v2/courses'+route, {
      method: write ? 'POST' : 'GET', credentials:'same-origin', redirect:'error', cache:'no-store',
      headers, body:JSON.stringify(body), signal:AbortSignal.timeout(90000),
    })
    if (!response.ok) {
      const error = await response.json().catch(()=>({}))
      throw new LearningFailure(error.code ?? 'unavailable',response.status,write?.key)
    }
    return await response.json()
  } catch (error) {
    if (error instanceof LearningFailure) throw error
    // A lost write response requires a receipt lookup, never an implicit second write.
    throw new LearningFailure(write ? 'unknown' : 'unavailable',0,write?.key)
  }
}
