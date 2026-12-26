// Show one existing presentation through Chrome. Never requests a new turn.
import { chromium } from "playwright"
import assert from "node:assert/strict"

assert.equal(process.env.LAB_SHOW_LIVE, "1")
const actor = process.env.LAB_ACTOR
const enrollment = process.env.LAB_ENROLLMENT_ID
const presentation = process.env.LAB_PRESENTATION_ID
const revision = process.env.LAB_PRESENTATION_REVISION
const uuid = value => typeof value === "string" && /^[a-f0-9-]{36}$/.test(value)
assert(["pilot-f9-ac03", "pilot-f9-import-check", "pilot-f6-f1-ac02", "pilot-f6-f1-ac03", "pilot-transfer-f6"].includes(actor))
assert(uuid(enrollment) && uuid(presentation) && revision)
const origin = "http://127.0.0.1:19550"
const browser = await chromium.launch({ channel: "chrome" })
try {
  const context = await browser.newContext({ viewport: { width: 1400, height: 1000 } })
  context.setDefaultTimeout(120000)
  const login = await context.request.post(origin + "/lab/login/" + actor, { headers: { Origin: origin } })
  assert.equal(login.status(), 200)
  const page = await context.newPage()
  const turns = []
  page.on("request", r => {
    if (r.method() === "POST" && new URL(r.url()).pathname.endsWith("/mastery/turn")) turns.push(true)
  })
  async function read() {
    const r = await context.request.get(origin + "/v2/courses/enrollments/" + enrollment + "/mastery",
      { timeout: 120000 })
    assert.equal(r.status(), 200)
    return r.json()
  }
  await page.goto(origin + "/?learning=1")
  await page.evaluate(a => sessionStorage.setItem("labWho", a), actor)
  await page.goto(origin + "/?learning=1&enrollment=" + enrollment)
  await page.locator("article.lc-mastery").waitFor()
  let view = await read()
  const p = view.presentations?.find(item => item.id === presentation)
  assert(p && String(p.revision) === revision, "Presentation or revision changed")
  assert(!view.questionId, "Question already open. Inspect before showing")
  assert.equal(view.lastAction?.status, "confirmed")
  const index = view.presentations.indexOf(p)
  const surface = page.getByRole("region", { name: "Показ преподавателя" }).nth(index)
  for (const part of p.requiredParts) {
    view = await read()
    const current = view.presentations.find(item => item.id === presentation)
    assert(current && String(current.revision) === revision)
    if (current.shownParts.includes(part)) continue
    const element = surface.locator("[data-visible-part=" + JSON.stringify(part) + "]").first()
    await element.waitFor()
    await element.scrollIntoViewIfNeeded()
    let seen = false
    for (let n = 0; n < 120; n++) {
      await page.waitForTimeout(1000)
      const refreshed = await read()
      if (refreshed.presentations.find(item => item.id === presentation)?.shownParts.includes(part)) {
        seen = true
        break
      }
    }
    assert(seen, "No visibility receipt for " + part)
  }
  view = await read()
  const shown = view.presentations.find(item => item.id === presentation)
  assert.equal(shown.status, "shown")
  assert.equal(turns.length, 0)
  console.log(JSON.stringify({ version: view.version, questionId: view.questionId,
    criteria: view.assessmentCriteria, presentation: { id: shown.id, revision: shown.revision,
      source: shown.public.source.id, status: shown.status, required: shown.requiredParts, shown: shown.shownParts },
    assistance: view.uncertainAssistance, lastAction: view.lastAction }))
} finally { await browser.close() }
