// One explicit teacher change at a closed meeting. Does not resume or submit.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'

assert.equal(process.env.LAB_APPSEC_TEACHER_CHANGE, '1')
const id = process.env.LAB_ENROLLMENT_ID
const profile = process.env.LAB_ASSESSMENT_PROFILE
const teacher = process.env.LAB_TEACHER_ID
const revision = Number(process.env.LAB_MEETING_REVISION)
assert(id && /^[0-9a-f-]{36}$/.test(id) && profile &&
  (process.env.LAB_TEACHER_READ === '1' || (teacher && revision > 0)))
const origin = 'http://127.0.0.1:19550'
const browser = await chromium.launch({ channel: 'chrome' })
try {
  const context = await browser.newContext()
  const page = await context.newPage()
  page.setDefaultTimeout(120000)
  async function get(path) {
    const response = await context.request.get(origin + '/v2/courses' + path)
    assert.equal(response.status(), 200)
    return response.json()
  }
  await page.goto(origin + '/?learning=1')
  await page.getByText('Проверка замысла').click()
  await page.getByRole('button', { name: profile, exact: true }).click()
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  await page.goto(origin + '/?learning=1&enrollment=' + id)
  const meetingPath = '/enrollments/' + id + '/mastery/meeting'
  const before = await get(meetingPath)
  const course = (await get('/progress')).courses.find(c => c.enrollmentId === id)
  if (process.env.LAB_TEACHER_READ === '1') {
    const mastery = await get('/enrollments/' + id + '/mastery')
    console.log(JSON.stringify({ meeting: before, teacherId: course?.teacherId,
      questionId: mastery.questionId, criteria: mastery.assessmentCriteria,
      presentations: mastery.presentations?.map(p => ({ id: p.id, status: p.status, public: p.public })) }))
    process.exitCode = 0
  } else {
  assert.equal(before.status, 'closed')
  assert.equal(before.revision, revision)
  assert(course && course.teacherId !== teacher)
  await page.getByLabel('Новый преподаватель').selectOption(teacher)
  const marker = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks',
    [id, 'teacher-change', before.id, revision].join('-') + '.json')
  writeFileSync(marker, JSON.stringify({ id, meeting: before.id, revision }), { mode: 0o600, flag: 'wx' })
  const response = page.waitForResponse(r => r.request().method() === 'POST' &&
    new URL(r.url()).pathname.endsWith('/mastery/meeting/change-teacher'))
  await page.getByRole('button', { name: 'Сменить преподавателя', exact: true }).click()
  assert.equal((await response).status(), 200)
  const after = await get(meetingPath)
  const updated = (await get('/progress')).courses.find(c => c.enrollmentId === id)
  assert.equal(after.id, before.id)
  assert.equal(after.status, 'closed')
  assert.equal(after.revision, before.revision + 1)
  assert.equal(updated.teacherId, teacher)
  const history = await get('/enrollments/' + id + '/meetings')
  assert(history.meetingIds.includes(before.id))
  console.log(JSON.stringify({ status: after.status, revision: after.revision,
    teacherChanged: true, previousMeetingRetained: true }))
  }
} finally {
  await browser.close()
}
