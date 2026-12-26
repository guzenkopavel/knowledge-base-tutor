/** C7 fixture runner. Synthetic accounts and speech only. Output is counters and labels. */
import { bindTts } from './tts-operator.ts'
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { chromium } from 'playwright'
import { learner, microphone, verifyBinding } from './live-fixtures'
import type { DTO } from '@persea/courses-contracts'
const url = process.env.COURSES_ORIGIN
assert(url === 'http://127.0.0.1:18850' && process.env.COURSES_MV_TEST === '1')
const multi = process.env.COURSES_TTS_ISOLATED === '1'
const db = new URL(process.env.COURSES_DSN!)
assert(db.port === (multi ? '19549' : '18849'))
if (multi) {
  assert(db.hostname === '127.0.0.1' && /^[LGXF]$/.test(process.env.PILOT_VOICE ?? ''))
  assert(process.argv.length === 3, 'One synthetic learner per audit')
}
const dir = mkdtempSync(join(tmpdir(), 'live-c7-'))

function audit(playback: string, samples: number, chars: number, commitment?: number[]) {
  const code = `
import json,sys,time
from services.courses.storage import connect,uid
from services.courses.companion_client import Companion
pid,size,length,counts=json.load(sys.stdin)
for _ in range(80):
 with connect() as db:
  rows=db.execute("select segment,played,total,span_end,complete,subject_id,delivery from delivery_parts where playback_id=%s order by segment",(pid,)).fetchall()
  if rows and rows[-1][4]:
   assert all(i==r[0] and r[1]==r[2] for i,r in enumerate(rows))
   assert rows[-1][3]==length and sum(r[1] for r in rows)==size
   if counts:
    committed=db.execute("select state from memory_dispatch where source_id=%s",(rows[0][6],)).fetchone()
    if committed==('committed',):
     packet=Companion('a','demo',rows[0][5],'tutor',None,uid()).context("Что ты обещал?")
     active=[(m["promised"],m["fulfilled"]) for m in packet["commitments"]]
     assert active and list(active[0])==counts
     break
   else:break
 time.sleep(.15)
else: raise RuntimeError('delivery incomplete')
`
  execFileSync('.venv/bin/python', ['-c', code], {
    input: JSON.stringify([playback, samples, chars, commitment]),
    stdio: ['pipe', 'pipe', 'ignore'],
    env: { ...process.env, COURSES_CONTEXT_TIMEOUT: '15' },
  })
}

type Chunk = { pcm: string; start: number; end: number }
function loopback(chunks: Chunk[], text: string, feedback: boolean) {
  // No text prompt, no remote calls, no persistent audio or transcripts.
  const code = String.raw`
import sys,base64,json,re,subprocess
import numpy as np
import mlx_whisper
from difflib import SequenceMatcher
model=".venv/cv-base"
chunks,text,feedback=json.load(sys.stdin)
segments=[]
requests=[]
pending=bytearray()
for frame in chunks:
 pending.extend(base64.b64decode(frame['pcm']))
 if frame['start']==frame['end']:continue
 fragment=text[frame['start']:frame['end']]
 if feedback:fragment=fragment.strip()
 lang='ru' if re.search('[а-яё]',fragment.lower()) else 'en' if re.search('[a-z]',fragment.lower()) else None
 if not segments or lang and segments[-1][0]!=lang: segments.append((lang,bytearray()))
 segments[-1][1].extend(pending)
 requests.append(json.dumps({'ru':lang=='ru','text':re.sub(r'[\[\]]',' ',fragment)}))
 pending=bytearray()
assert not pending
fresh=subprocess.check_output(['.venv/bin/course-synth'],input=('\n'.join(requests)+'\n').encode(),env={'PATH':'/usr/bin:/bin'},timeout=45).splitlines()
reference=b''.join(base64.b64decode(line) for line in fresh)
exact=reference==b''.join(group[1] for group in segments)
result=[]
for lang,data in segments:
 pcm=np.frombuffer(data,dtype='<i2').astype('float32')/32768
 wave=np.interp(np.arange(0,len(pcm),1.5),np.arange(len(pcm)),pcm).astype('float32')
 result.append(mlx_whisper.transcribe(wave,path_or_hf_repo=model,language=lang,task='transcribe',temperature=0,condition_on_previous_text=False,verbose=None)['text'])
def norm(value):
 digits={'1':'один','2':'два'}
 return [digits.get(w,w) for w in re.findall(r'\w+',value.casefold().replace('ё','е'))]
expected,received=norm(text),norm(" ".join(result))
important=set('один два две не нет без самостоятельно вежливая просьба количество how many образцом назван вопроса'.split())
print(json.dumps(dict(exact=exact,similarity=round(100*SequenceMatcher(None,expected,received).ratio()),critical=[w for w in expected if w in important]==[w for w in received if w in important],start=bool(received) and received[0]==expected[0],end=bool(received) and received[-1]==expected[-1])))
`
  return JSON.parse(
    execFileSync('services/voice-input/.venv/bin/python', ['-c', code], {
      input: JSON.stringify([chunks, text, feedback]),
      encoding: 'utf8',
      stdio: ['pipe', 'pipe', 'ignore'],
      env: {
        HOME: process.env.HOME,
        PATH: process.env.PATH,
        HF_HUB_OFFLINE: '1',
        HF_HOME: process.env.HF_HOME,
      },
    }),
  )
}

let stage = ''
async function run(group: string) {
  stage = 'login'
  const args = ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream']
  if (group === 'T' || group === 'edit' || group.startsWith('voice-')) {
    const mic = microphone(mkdtempSync(join(dir, 'wave-')), false, 1100, group === 'T' ? 'T.' : group === 'edit' ? 'Can I have one towel, please?' : undefined)
    args.push('--use-file-for-fake-audio-capture=' + mic.path)
  }
  const browser = await chromium.launch({ channel: 'chrome', ignoreDefaultArgs: ['--mute-audio'], args })
  try {
    const page = await browser.newPage({ viewport: { width: 1320, height: 1200 } })
    page.setDefaultTimeout(40000)
    const click = (name: string) => page.getByRole('button', { name, exact: true }).click()
    const output = new Map<
      string,
      { received: number; played: number; end: boolean; audible: boolean; did: string; chunks: Chunk[] }
    >()
    let fid = '',
      latest: DTO['Progress'] | undefined
    page.on('response', async (r) => {
      if (r.ok() && r.url().endsWith('/progress')) latest = await r.json()
    })
    const received = (payload: string | Buffer) => {
        if (typeof payload !== 'string') return
        const e = JSON.parse(payload)
        if (e.type === 'course.v2.speaking') {
          fid = e.playbackId
          output.set(fid, { received: 0, played: 0, end: false, audible: false, did: '', chunks: [] })
        }
        const row = output.get(e.playbackId)
        if (!row) return
        if (e.type === 'course.v2.audio') {
          const buf = Buffer.from(e.pcm, 'base64')
          row.received += buf.length / 2
          row.audible ||= buf.some((b) => b !== 0)
          row.did = e.deliveryId
          assert.equal(e.sampleRate, 24000)
          if (process.env.C7_LOOPBACK === '1')
            row.chunks.push({ pcm: e.pcm, start: e.spanStart, end: e.spanEnd })
        }
        if (e.type === 'course.v2.audioEnd') row.end = true
    }
    const sent = (payload: string | Buffer) => {
        if (typeof payload !== 'string') return
        const e = JSON.parse(payload)
        if (e.type === 'course.v2.played') output.get(e.playbackId)!.played += e.playedSamples
    }
    const loss = group === 'voice-auto-before' || group === 'voice-auto-after'
    const before = group === 'voice-auto-before'
    let dropped = false, speaks = 0
    let disconnect: (()=>Promise<void>) | undefined
    const binding = multi ? await bindTts(page, 1, {
      connected(drop) { disconnect = drop },
      received,
      sent(raw) {
        if (typeof raw === 'string' && JSON.parse(raw).type === 'course.v2.speak') speaks++
        sent(raw)
      },
      disconnectAt(raw) {
        if (!loss || dropped) return false
        const e = JSON.parse(String(raw))
        if (before) {
          if (e.type === 'course.v2.start') {
            dropped = true
            setTimeout(() => void disconnect?.(), 300)
          }
          return false
        }
        dropped = e.type === 'course.v2.final' && e.decision?.status === 'accepted'
        return dropped
      },
    }) : undefined
    if (!multi) page.on('websocket', (ws) => {
      ws.on('framereceived', ({ payload }) => received(payload))
      ws.on('framesent', ({ payload }) => sent(payload))
    })
    if (group === 'blocked')
      await page.addInitScript(() => {
        const resume = AudioContext.prototype.resume
        AudioContext.prototype.resume = function () {
          AudioContext.prototype.resume = resume
          return this.suspend()
        }
      })
    await page.goto(url!)
    await page.getByLabel('Ключ доступа').fill(learner())
    await click('Войти')
    await page.locator('.course').filter({ hasText: 'Редакция 1' }).first().click()
    const opened = page.waitForResponse((r) => r.ok() && /\/enrollments\/[^/]+$/.test(r.url()))
    await click('Начать')
    verifyBinding((await (await opened).json()).enrollmentId)
    await page.locator('textarea:enabled').waitFor()
    const toggle = page.getByTestId('auto-speak')
    await toggle.waitFor()
    async function enable(on: boolean) {
      if ((await toggle.getAttribute('aria-pressed')) !== String(on)) await toggle.click()
    }
    async function heard(id: string, text: string, prior: number, counts?: number[]) {
      stage += '-audio'
      await page.getByRole('button', { name: 'Остановить', exact: true }).waitFor()
      await page.getByRole('button', { name: 'Остановить', exact: true }).waitFor({ state: 'hidden' })
      await page.waitForTimeout(100)
      const row = output.get(fid)
      assert(
        output.size === prior + 1 &&
          row &&
          row.end &&
          row.did === id &&
          row.audible &&
          row.played === row.received,
      )
      stage += '-db'
      if (multi) assert.equal(binding?.()?.profile, process.env.PILOT_VOICE)
      audit(fid, row.played, Array.from(text).length, counts)
      if (row.chunks.length) stage += '-asr'
      const asr = row.chunks.length ? loopback(row.chunks, text, !stage.startsWith('P')) : undefined
      row.chunks = []
      console.log(JSON.stringify({ group, stage, samples: row.played, counts, asr }))
      if (asr && (!multi || process.env.PILOT_VOICE === 'L')) assert(asr.exact, 'Browser audio differs from independent synthesis')
    }
    async function answer(label: string, text: string, pattern: RegExp, credit: number) {
      stage = label
      await enable(true)
      await page.getByLabel('Ваш ответ').fill(text)
      const prior = output.size
      const wait = page.waitForResponse((r) => r.url().endsWith('/feedback-deliveries') && r.ok())
      await click('Отправить')
      const feedback: DTO['FeedbackDelivery'] = await (await wait).json()
      const message = feedback.parts.map((p) => p.text).join(' ')
      const rendered = await page.getByTestId('teacher-feedback').innerText()
      assert(rendered === message && pattern.test(message))
      assert(latest?.attempts.at(-1)?.result?.credit.length === credit)
      await heard(feedback.deliveryId, message, prior)
      if (group === 'edit' && label === 'A11') {
        stage = 'A11-replay'
        const before = JSON.stringify(latest?.attempts)
        const old = fid
        await page.getByTestId('replay-feedback').click()
        await heard(feedback.deliveryId, message, prior + 1)
        assert.notEqual(fid, old)
        assert.equal(JSON.stringify(latest?.attempts), before)
      }
    }
    async function next() {
      await click('Дальше')
      await page.locator('textarea:enabled').waitFor()
    }
    async function say(label: string, question: string, match: RegExp, avoid: RegExp, counts?: number[]) {
      stage = label
      await enable(true)
      await page.getByLabel(label === 'P4-role' ? 'Реплика в роли' : 'Личное сообщение').fill(question)
      const prior = output.size
      async function post() {
        const pending = page.waitForResponse((r) => r.url().endsWith('/messages'))
        await click('Отправить')
        return pending
      }
      let response = await post()
      if (response.status() === 412) {
        console.log(JSON.stringify({ group, stage, retry: 412 }))
        await page.waitForTimeout(2000)
        response = await post()
      }
      if (!response.ok()) stage += '-http-' + response.status()
      assert(response.ok())
      const reply: DTO['MessageReply'] = await response.json()
      const box = page.locator('.dialogue p:last-child')
      await box.scrollIntoViewIfNeeded()
      const text = await box.innerText()
      if (text !== reply.text || reply.memoryState !== 'ready') stage += '-state-' + reply.memoryState
      assert(text === reply.text && reply.memoryState === 'ready')
      if (!match.test(text) || avoid.test(text)) stage += '-meaning'
      assert(match.test(text) && !avoid.test(text))
      await heard(reply.messageId, text, prior, counts)
      return text
    }

    if (group.startsWith('voice-') || group === 'blocked') {
      stage = group
      const auto = group.includes('-auto-')
      const speech = !group.endsWith('-off')
      assert.equal(await toggle.getAttribute('aria-pressed'), 'false')
      if (auto) await click('Автоматически')
      const mode = auto ? 'Автоматически' : 'С проверкой'
      await page.getByRole('button', { name: mode, pressed: true }).waitFor()
      await enable(speech)
      await page.getByRole('button', { name: mode, pressed: true }).waitFor()
      await page.getByText('Микрофон выключен').waitFor()
      if (loss) {
        assert(multi && auto && speech)
        stage = 'turn-lookup'
        const read = () => page.waitForResponse(r => r.url().includes('/lesson/turns/') &&
          r.request().method() === 'GET' && r.ok(), {timeout:15000})
        const receipt = read()
        await click('Говорить')
        let status = (await (await receipt).json()).status
        assert(dropped && binding?.())
        if (status === 'recording') {
          await page.waitForTimeout(1200)
          const refreshed = read()
          await click('Сверить ответ')
          status = (await (await refreshed).json()).status
        }
        stage = 'receipt-' + status
        assert.equal(status, before ? 'discarded' : 'accepted')
        if (before) await page.getByRole('button', {name:'Говорить',exact:true,disabled:false}).waitFor()
        else await page.getByTestId('teacher-feedback').waitFor()
        await page.waitForTimeout(1500)
        stage = 'progress'
        assert(latest)
        const results = latest.attempts.filter(a=>a.result)
        assert.equal(results.length, before ? 0 : 1)
        if (!before) assert.deepEqual(results[0].result?.credit,['polite-request'])
        assert.equal(speaks,0)
        assert.equal(output.size,0)
        console.log(JSON.stringify({group,stage,status,speaks,graded:results.length}))
        return
      }
      if (group === 'blocked') {
        await page.getByLabel('Ваш ответ').fill('Could I get a cup of tea, please?')
      } else await click('Говорить')
      if (!auto) {
        await page.waitForFunction(() => /tea/i.test(document.querySelector('textarea')?.value || ''))
        assert(!latest?.attempts.some((a) => a.result))
      }
      const pending = page.waitForResponse((r) => r.url().endsWith('/feedback-deliveries') && r.ok())
      if (!auto) await click('Отправить')
      const feedback: DTO['FeedbackDelivery'] = await (await pending).json()
      const message = feedback.parts.map((p) => p.text).join(' ')
      assert.equal(await page.getByTestId('teacher-feedback').innerText(), message)
      assert.equal(latest?.attempts.at(-1)?.result?.credit.length, 1)
      if (!speech || group === 'blocked') {
        if (group === 'blocked') await page.getByText(/Браузер заблокировал звук/).waitFor()
        await page.waitForTimeout(600)
        assert.equal(output.size, 0)
        await click('Повторить разбор')
      }
      await heard(feedback.deliveryId, message, 0)
      assert.equal(latest?.attempts.length, 1)
      await page.getByRole('button', { name: 'Дальше' }).waitFor()
    } else if (group === 'edit') {
      await answer('A11', 'Can I have tea, please?', /самостоятельно/i, 1)
      await next()
      stage = 'A07-edit'
      await page.getByRole('button', {name:'С проверкой', pressed:true}).waitFor()
      const before = output.size
      await click('Говорить')
      await page.waitForFunction(() => /\b(one|1) towel/i.test(document.querySelector('textarea')?.value || ''))
      assert.equal(output.size, before)
      assert.equal(latest?.attempts.filter(a=>a.result).length, 1)
      await answer('A07', 'Can I have two towels, please?', /количество верны.*самостоятельно/i, 2)
      assert.equal(latest?.attempts.length, 2)
    } else if (group === 'A02') {
      await answer('A02', 'Could I get a cup of tea, please?', /самостоятельно/i, 1)
    } else if (group === 'A03') {
      await answer('A03', 'Could I have water, please?', /Сверь напиток с заказом/i, 0)
      await next()
      await answer('A05', 'May I have some water, please?', /самостоятельно/i, 1)
      await next()
      stage = 'A08'
      const size = output.size
      const skip = page.waitForResponse((r) => r.url().endsWith('/feedback-deliveries') && r.ok())
      await click('Пропустить')
      const delivery: DTO['FeedbackDelivery'] = await (await skip).json()
      const message = delivery.parts.map((p) => p.text).join(' ')
      assert(/пропущено без оценки/i.test(message))
      await heard(delivery.deliveryId, message, size)
      assert.equal(latest?.attempts.at(-1)?.state, 'skipped')
      assert.equal(latest?.attempts.at(-1)?.result?.credit.length, 0)
      console.log(JSON.stringify({ group, stage, skipped: true }))
    } else if (group === 'A10') {
      await answer('A01', 'Tea.', /Напиток назван.*вежливую просьбу/i, 0)
      await next()
      await answer('A05', 'May I have some water, please?', /самостоятельно/i, 1)
      await next()
      await answer('A10', 'Two towels.', /Количество верное.*вежливую просьбу/i, 1)
    } else if (group === 'A04') {
      stage = 'hint'
      await click('Подсказка')
      await page.getByText('Can I have tea, please?', { exact: true }).waitFor()
      stage = 'hint-play'
      await click('Озвучить')
      await page.waitForFunction(() =>
        document.querySelector('.voice-actions')?.textContent?.includes('Остановить'),
      )
      for (let i = 0; i < 100 && !output.get(fid)?.played; i++) await page.waitForTimeout(40)
      await click('Остановить')
      assert(output.get(fid)?.played)
      stage = 'resume'
      await click('Пауза')
      await click('Продолжить')
      await answer('A04', 'Can I have tea, please?', /С образцом.*без образца/i, 0)
      await next()
      await answer('A05', 'May I have some water, please?', /самостоятельно/i, 1)
      await next()
      await answer('A06', 'Could I have one towel, please?', /вежливая.*Сверь количество/i, 1)
      await next()
      await answer('A09', 'Could I get three pillows, please?', /количество верны.*самостоятельно/i, 2)
      assert.equal(latest?.attempts.length, 4)
      await page.getByRole('heading', { name: 'Курс завершён' }).waitFor()
    } else if (group === 'A11' || group === 'A06' || group === 'mix') {
      await answer('A11', 'Can I have tea, please?', /самостоятельно/i, 1)
      await next()
      if (group === 'A11')
        await answer('A07', 'Can I have two towels, please?', /количество верны.*самостоятельно/i, 2)
      else {
        await answer('A06', 'Could I have one towel, please?', /вежливая.*Сверь количество/i, 1)
        if (group === 'mix') {
          await next()
          await answer('repeat', 'Could I have one pillow, please?', /How many\?/, 1)
        }
      }
    } else if (group === 'T' || group === 'A01') {
      if (group === 'T') {
        stage = 'T'
        await enable(true)
        await click('Автоматически')
        await page.getByRole('button', { name: 'Автоматически', pressed: true }).waitFor()
        await click('Говорить')
        await page.getByText('Микрофон включён').waitFor()
        await page.getByText('Микрофон выключен').waitFor()
        const draft = await page.getByLabel('Ваш ответ').inputValue()
        console.log(
          JSON.stringify({
            group,
            letter: /^T[.?!]?$/i.test(draft),
            unsubmitted: !latest?.attempts.some((a) => !!a.result),
          }),
        )
        assert(/^T[.?!]?$/i.test(draft) && !latest?.attempts.some((a) => !!a.result))
      }
      await answer('A01', 'Tea.', /Напиток назван.*вежливую просьбу/i, 0)
      await next()
      await answer('repeat', 'Water.', /Начни с вопроса/i, 0)
    } else if (group === 'hotel') {
      await answer('A02', 'Could I get a cup of tea, please?', /самостоятельно/i, 1)
      await next()
      await click('В роли')
      await say(
        'P4-role',
        'My name is Evan. Is my hotel room ready?',
        /[a-z]{3,}/i,
        /пример|обещ|promise|example|weather|Maple|Alice/i,
      )
    } else if (group === 'P') {
      await click('Лично')
      await say(
        'P1',
        'После задания пообещай мне один пример о погоде. Сейчас только подтверди договорённость.',
        /(?:один|1) (?:короткий )?пример/i,
        /(?:два|2)/i,
        [1, 0],
      )
      await say(
        'P3',
        'Поменяем план. После проверки дай два коротких примера о погоде вместо одного. Договорились?',
        /(?:два|2).*примера/i,
        /(?:один|1)/i,
        [2, 0],
      )
      await click('Задание')
      await answer('A02', 'Could I get a cup of tea, please?', /самостоятельно/i, 1)
      await click('Лично')
      const first = await say(
        'P3-first',
        'Задание закончено, приведи первый обещанный пример.',
        /./,
        /Maple|Cedar/i,
        [2, 1],
      )
      await say('P3-repeat', 'Повтори тот же пример дословно, пожалуйста.', /./, /Maple|Cedar/i, [2, 1])
      await click('Задание')
      await next()
      await click('В роли')
      await say(
        'P4-role',
        'I am checking in. What do I need?',
        /[a-z]{3,}/i,
        /пример|обещ|promise|example|weather|Maple|Alice/i,
      )
      await click('Задание')
      await answer('A07', 'Can I have two towels, please?', /количество верны.*самостоятельно/i, 2)
      await click('Лично')
      const second = await say(
        'P4-second',
        'А теперь дай второй, другой пример.',
        /./,
        /Maple|Cedar|Evan/i,
        [2, 2],
      )
      assert(first !== second)
    } else throw Error('Unknown group')
  } finally {
    await browser.close()
  }
}
try {
  let failures = 0
  for (const group of process.argv.slice(2)) {
    try {
      await run(group)
    } catch (e) {
      console.error(JSON.stringify({ group, stage, error: e instanceof Error ? e.name : 'failure' }))
      failures++
    }
  }
  assert(process.argv.length > 2 && !failures)
} finally {
  rmSync(dir, { recursive: true, force: true })
}
