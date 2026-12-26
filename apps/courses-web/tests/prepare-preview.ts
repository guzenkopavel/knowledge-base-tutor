/** Controlled transport in real Chrome. Build with VITE_COURSES_LIVE_PREPARE=1. */
import assert from 'node:assert/strict'
import { chromium } from 'playwright'
import { preview } from 'vite'
import view from '../../../packages/courses-contracts/examples/enrollment.json'
import { courseControl, type CourseControl } from '@voice/voice-protocol/course-v2'

function gate() {
  let resolve!: () => void
  const promise = new Promise<void>(done => { resolve = done })
  return {promise, resolve}
}
const server = await preview({ preview: {host: '127.0.0.1', port: 19947, strictPort: true} })
const browser = await chromium.launch({channel: process.env.CHROME_CHANNEL})
const url = 'ws://127.0.0.1:19948/course.v2'
try {
  for (const test of ['reply-first', 'ready-first', 'busy', 'old', 'expired', 'stop', 'off', 'autoplay', 'hidden', 'lost-ready', 'shown-failed', 'mode-change', 'reload', 'message-failed']) {
    const page = await browser.newPage()
    page.setDefaultTimeout(30000)
    const ticket = gate()
    const answer = gate()
    const submitted = gate()
    const attempted = gate()
    const opened = gate()
    const spoken = gate()
    const shown = gate(), closed = gate()
    const messageKeys: (string | undefined)[] = []
    let closeReady = () => {}
    const events: CourseControl[] = []
    let preparations=0, replacements=0
    await page.addInitScript((denied) => {
      Reflect.set(window, 'accesses', 0)
      navigator.mediaDevices.getUserMedia = async () => {
        Reflect.set(window, 'accesses', Reflect.get(window, 'accesses') + 1)
        throw Error('no mic')
      }
      if (denied) AudioContext.prototype.resume = () => Promise.reject(new DOMException('', 'NotAllowedError'))
    }, test === 'autoplay')
    await page.routeWebSocket(url, ws => {
      closeReady = () => { void ws.close() }
      ws.onClose(() => closed.resolve())
      ws.onMessage(raw => {
        const event = courseControl.parse(JSON.parse(String(raw)))
        events.push(event)
        if (event.type === 'course.v2.open') {
          ws.send(JSON.stringify({type:'course.v2.ready', callId:event.callId}))
          opened.resolve()
        }
        if (event.type === 'course.v2.speak') spoken.resolve()
      })
    })
    await page.route('**/v1/courses/**', async route => {
      const request=route.request()
      const path=new URL(request.url()).pathname.split('/').pop()
      const reply=(json:unknown,status=200)=>route.fulfill({json,status})
      switch(path) {
        case 'session': return reply({sessionId:'s',csrf:'c'})
        case 'catalog': return reply({version:1,courses:[{...view,title:'Английский A1'}]})
        case 'e-1': return reply(view)
        case 'progress': return reply({goals:[],attempts:[]})
        case 'lesson': return reply({lessonId:'l',scopeRev:'s',generation:1,mode:'review',modeRev:1,
          role:'Бариста',agentId:'tutor',agents:['tutor'],scenes:[],scope:'personal',conversation:true,
          memoryState:'ready',capabilities:{voice:true,memory:true}})
        case 'live-capabilities': return reply({protocols:['course.v1','course.v2'],feedback:true,wait:true,autoSpeak:true})
        case 'live-calls': replacements++; return reply({},409)
        case 'live-call-preparations':
          preparations++
          assert.equal(request.headers()['if-match'],'"4"')
          assert.equal(request.headers()['x-csrf-token'],'c')
          assert.ok(request.headers()['idempotency-key'])
          assert.equal(request.postDataJSON().protocol,'course.v2')
          attempted.resolve()
          await ticket.promise
          if (test==='busy') return reply({code:'call_busy'},409)
          if (test==='old') return reply({},404)
          return reply({url,callId:'c',ticket:'fixture',expiresAt:test==='expired'?'2000-01-01T00:00:00Z':'2099-01-01T00:00:00Z'})
        case 'messages':
          messageKeys.push(request.headers()['idempotency-key'])
          submitted.resolve()
          await answer.promise
          if (test==='message-failed' && messageKeys.length===1) return reply({code:'unavailable'},503)
          return reply({messageId:'m',text:'Viola.',contentRev:1,digest:'hash',memoryState:'ready'})
        case 'shown':
          shown.resolve()
          return test==='shown-failed' ? reply({code:'unavailable'},500) : reply({})
        case 'mode': return reply({mode:'auto',modeRev:2})
        default: throw Error('Unexpected route')
      }
    })
    const wait = async (done:Promise<void>) => {
      let timer:ReturnType<typeof setTimeout> | undefined
      try {
        await Promise.race([done, new Promise<never>((_,reject)=>{
          timer=setTimeout(()=>reject(Error(test + ' timed out')),15000)
        })])
      } finally {clearTimeout(timer)}
    }
    await page.goto('http://127.0.0.1:19947')
    await page.getByText('Английский A1').click()
    const toggle=page.getByTestId('auto-speak')
    await toggle.waitFor()
    if (test !== 'off') await toggle.click()
    await page.getByLabel('Личное сообщение').fill('What do I play?')
    assert.equal(preparations,0)
    await page.getByRole('button',{name:'Отправить',exact:true}).click()
    await wait(submitted.promise)
    if(test!=='off')await wait(attempted.promise)
    if(['ready-first','lost-ready','shown-failed','message-failed'].includes(test)){
      ticket.resolve()
      await wait(opened.promise)
      assert.equal(events.length,1)
    }
    if(test==='lost-ready') {
      closeReady()
      await page.waitForTimeout(100)
    }
    if(test==='hidden') await page.evaluate(()=>{
      Object.defineProperty(document,'hidden',{configurable:true,value:true})
      Object.defineProperty(document,'visibilityState',{configurable:true,value:'hidden'})
      document.dispatchEvent(new Event('visibilitychange'))
    })
    if(test==='mode-change') {
      await page.getByRole('button',{name:'Автоматически',exact:true}).click()
      await page.getByRole('button',{name:'Автоматически',exact:true}).waitFor()
      await page.waitForTimeout(50)
    }
    if(test==='message-failed') {
      answer.resolve()
      await page.getByText(/Нет подтверждения операции/).waitFor()
      await wait(closed.promise)
      assert.equal(events.filter(e=>e.type==='course.v2.speak').length,0)
      ticket.resolve()
      await page.getByRole('button',{name:'Отправить',exact:true}).click()
      await page.getByText('Viola.',{exact:true}).waitFor()
      await wait(spoken.promise)
      assert.equal(messageKeys.length,2)
      assert.ok(messageKeys[0] && messageKeys[0]===messageKeys[1])
    } else if(test==='reload') {
      await page.reload()
      answer.resolve()
      ticket.resolve()
      await page.getByText('Английский A1').click()
      await page.getByTestId('auto-speak').waitFor()
    } else {
      answer.resolve()
      await page.getByText('Viola.',{exact:true}).waitFor()
      if(test==='shown-failed') await wait(shown.promise)
      if(test==='shown-failed') await page.getByText(/Нет подтверждения операции/).waitFor()
      if(test==='stop')await toggle.click()
      ticket.resolve()
    }
    const success=test==='ready-first'||test==='reply-first'||test==='message-failed'
    if(success)await wait(spoken.promise)
    else if(['busy','old','expired'].includes(test)) await page.getByText(/Автоозвучивание недоступно/).waitFor()
    await page.waitForLoadState('networkidle')
    assert.equal(preparations,test==='off'?0:test==='message-failed'?2:1)
    assert.equal(replacements,0)
    assert.equal(await page.evaluate(()=>Reflect.get(window,'accesses')),0)
    const reads=events.filter(e=>e.type==='course.v2.speak')
    assert.equal(reads.length,success?1:0)
    if(success)assert.equal(reads[0].deliveryId,'m')
    await page.close()
    console.log('passed',test)
  }
  // Two tabs in the same browser context own separate intentions and sockets.
  {
    const context = await browser.newContext()
    const tabs = await Promise.all([context.newPage(), context.newPage()])
    const answers = [gate(), gate()], submitted = [gate(), gate()], spoken = [gate(), gate()]
    const controls: CourseControl[][] = [[], []]
    for (const [i, page] of tabs.entries()) {
      await page.routeWebSocket(url, ws => ws.onMessage(raw => {
        const event = courseControl.parse(JSON.parse(String(raw)))
        controls[i].push(event)
        if (event.type === 'course.v2.open')
          ws.send(JSON.stringify({type:'course.v2.ready', callId:event.callId}))
        if (event.type === 'course.v2.speak') spoken[i].resolve()
      }))
      await page.route('**/v1/courses/**', async route => {
        const path = new URL(route.request().url()).pathname.split('/').pop()
        const reply = (json: unknown) => route.fulfill({json})
        switch (path) {
          case 'session': return reply({sessionId:'s',csrf:'c'})
          case 'catalog': return reply({version:1,courses:[{...view,title:'Английский A1'}]})
          case 'e-1': return reply(view)
          case 'progress': return reply({goals:[],attempts:[]})
          case 'lesson': return reply({lessonId:'l',scopeRev:'s',generation:1,mode:'review',modeRev:1,
            role:'Бариста',agentId:'tutor',agents:['tutor'],scenes:[],scope:'personal',
            conversation:true,memoryState:'ready',capabilities:{voice:true,memory:true}})
          case 'live-capabilities': return reply({protocols:['course.v1','course.v2'],feedback:true,wait:true,autoSpeak:true})
          case 'live-call-preparations':
            return reply({url,callId:'c'+i,ticket:'fixture',expiresAt:'2099-01-01T00:00:00Z'})
          case 'messages':
            submitted[i].resolve()
            await answers[i].promise
            return reply({messageId:'m'+i,text:'Reply '+i,contentRev:1,digest:'hash',memoryState:'ready'})
          case 'shown': return reply({})
          default: throw Error('Unexpected route '+path)
        }
      })
    }
    for (const page of tabs) {
      await page.goto('http://127.0.0.1:19947')
      await page.getByText('Английский A1').click()
      await page.getByTestId('auto-speak').click()
      await page.getByLabel('Личное сообщение').fill('Hello')
      await page.getByRole('button',{name:'Отправить',exact:true}).click()
    }
    await Promise.all(submitted.map(s=>s.promise))
    await tabs[1].getByTestId('auto-speak').click()
    answers.forEach(a=>a.resolve())
    await spoken[0].promise
    await Promise.all(tabs.map(p=>p.waitForLoadState('networkidle')))
    assert.equal(controls[0].filter(c=>c.type==='course.v2.speak').length,1)
    assert.equal(controls[1].filter(c=>c.type==='course.v2.speak').length,0)
    await context.close()
    console.log('passed two-windows')
  }

} finally {
  await browser.close()
  server.httpServer.close()
}
