import type { Page } from 'playwright'
import { checkCapabilities } from '@persea/courses-contracts'
import { isDeepStrictEqual } from 'node:util'

type Catalog = { courses: { course: string; edition: string; editionId: string; title: string;
  enrollmentId?: string | null; requiredCapabilities?: string[] | null }[] }
type View = { course?: unknown; edition?: unknown; editionId?: unknown; lesson?: unknown; current?: { activity?: unknown } | null }
export const courseId = 'english-foundations'
export function checkCatalog(catalog: Catalog) {
  if (!Array.isArray(catalog?.courses)) throw Error('Invalid course catalog')
  const matches = catalog.courses.filter(c => c.course === courseId && c.edition === '1')
  if (matches.length !== 1 || typeof matches[0].editionId !== 'string' || !matches[0].editionId ||
      typeof matches[0].title !== 'string' || !matches[0].title ||
      catalog.courses.filter(c => c.title === matches[0].title && c.edition === '1').length !== 1)
    throw Error('Ambiguous course catalog')
  return matches[0]
}
export function checkCourseView(view: View, editionId: string, lesson: 'cafe' | 'hotel') {
  const activity = lesson === 'cafe' ? 'cafe.order' : 'hotel.towels'
  if (!view || view.course !== courseId || view.edition !== '1' || view.editionId !== editionId ||
      view.lesson !== lesson || view.current?.activity !== activity)
    throw Error('Unexpected course activity')
}
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/
function postTo(page: Page, path: string) {
  const url = new URL(path, page.url()).href
  return page.waitForResponse(r => r.url() === url && r.request().method() === 'POST')
}
export async function loginRegistered(page: Page, token: string) {
  await page.getByLabel('Ключ доступа').fill(token)
  const [response] = await Promise.all([
    postTo(page, '/v1/courses/session'),
    page.getByRole('button', { name: 'Войти', exact: true }).click(),
  ])
  if (!response.ok()) throw Error('Course login unavailable')
}
export async function selectRegisteredCourse(page: Page, onEnroll: () => void = () => {}) {
  const response = await page.request.get(new URL('/v1/courses/catalog', page.url()).href)
  if (!response.ok()) throw Error('Course catalog unavailable')
  const course = checkCatalog(await response.json())
  checkCapabilities(course)
  if (course.enrollmentId) throw Error('Course already enrolled')
  const card = page.locator('.course').filter({ has: page.getByRole('heading', { name: course.title, exact: true }) })
    .filter({ has: page.getByText('Редакция 1', { exact: true }) })
  await card.waitFor({ state: 'visible' })
  if (await card.count() !== 1) throw Error('Ambiguous course card')
  onEnroll()
  const [enrolled] = await Promise.all([postTo(page, '/v1/courses/enrollments'), card.click()])
  if (!enrolled.ok()) throw Error('Course enrollment unavailable')
  const enrollment = (await enrolled.json()).enrollmentId
  if (typeof enrollment !== 'string' || !uuid.test(enrollment)) throw Error('Invalid enrollment')
  return { editionId: course.editionId, enrollment }
}
export async function checkEnrollment(page: Page, enrollment: string, editionId: string, lesson: 'cafe' | 'hotel') {
  if (!uuid.test(enrollment)) throw Error('Invalid enrollment')
  const response = await page.request.get(new URL('/v1/courses/enrollments/' + enrollment, page.url()).href)
  if (!response.ok()) throw Error('Course enrollment unavailable')
  const view = await response.json()
  if (view.enrollmentId !== enrollment) throw Error('Unexpected enrollment')
  checkCourseView(view, editionId, lesson)
}

// Match the heading to the authoritative view and the most recent verdict.
// Completion has no "next" action and shows the confirmed answer instead.
export function gradeHeading(view: any, attempt: any, expected: 'confirmed' | 'skipped' = 'confirmed'):
    'Результат попытки' | 'Курс завершён' {
  if (!view || view.pendingOperation || view.current || !attempt ||
      !['in_lesson', 'between_lessons', 'completed'].includes(view.state) ||
      attempt.state !== expected || !attempt.result ||
      !isDeepStrictEqual(view.feedback, attempt.result)) throw Error('Unexpected grade state')
  if (expected === 'skipped' && (attempt.answer !== undefined ||
      !Array.isArray(attempt.result.credit) || attempt.result.credit.length !== 0 ||
      !attempt.result.criteria || Object.keys(attempt.result.criteria).length !== 0))
    throw Error('Unexpected skipped grade')
  if (view.state === 'completed') {
    if (expected !== 'confirmed' || !Array.isArray(view.allowedActions) || view.allowedActions.length !== 0 ||
        typeof attempt.answer !== 'string' || !attempt.answer) throw Error('Unexpected final grade')
    return 'Курс завершён'
  }
  if (!Array.isArray(view.allowedActions) || !view.allowedActions.includes('next'))
    throw Error('Unexpected next grade')
  return 'Результат попытки'
}

export async function waitGradeResult(page: Page, enrollment: string, expected: 'confirmed' | 'skipped' = 'confirmed') {
  if (!uuid.test(enrollment)) throw Error('Invalid enrollment')
  await page.getByRole('heading', { name: /^(Результат попытки|Курс завершён)$/ }).waitFor()
  const base = new URL('/v1/courses/enrollments/' + enrollment, page.url()).href
  const [v, p] = await Promise.all([page.request.get(base), page.request.get(base + '/progress')])
  if (!v.ok() || !p.ok()) throw Error('Course grade unavailable')
  const view = await v.json(), progress = await p.json()
  if (view.enrollmentId !== enrollment || !Array.isArray(progress.attempts)) throw Error('Unexpected grade binding')
  const attempt = progress.attempts.at(-1)
  const heading = gradeHeading(view, attempt, expected)
  await page.getByRole('heading', { name: heading, exact: true }).waitFor()
  if (heading === 'Курс завершён')
    await page.locator('.help').getByText(attempt.answer, { exact: true }).waitFor()
  return heading
}
