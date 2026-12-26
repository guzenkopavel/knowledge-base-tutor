/** T-010. Synthetic v2 frames, real browser scheduling, capture and output cursor. */
import { chromium } from 'playwright'
import { preview } from 'vite'
import assert from 'node:assert/strict'
import view from '../../../packages/courses-contracts/examples/enrollment.json'
import { courseControl, type CourseControl } from '@voice/voice-protocol/course-v2'
const server = await preview({ preview: { host:'127.0.0.1', port:19945, strictPort:true } })
const browser = await chromium.launch({
  channel:process.env.CHROME_CHANNEL,
  args:['--use-fake-device-for-media-stream','--use-fake-ui-for-media-stream'],
})
try {
  const context = await browser.newContext()
  const page = await context.newPage()
  page.setDefaultTimeout(4000)
  const url = 'ws://127.0.0.1:19946/course.v2'
  let submitted=false
  let resolved=false
  const log:CourseControl[]=[]
  const pcm=Buffer.from(new Int16Array(4800).fill(20).buffer).toString('base64')
  let emit:(frame:object)=>void
  await context.routeWebSocket(url, ws=>{
    emit = frame => ws.send(JSON.stringify(frame))
    ws.onMessage(data=>{
      if(typeof data!=='string')return
      const control=courseControl.parse(JSON.parse(data))
      log.push(control)
      if(control.type==='course.v2.open') emit({type:'course.v2.ready',callId:control.callId})
    })
  })
  await context.route('**/v1/courses/**', async route=>{
    const path=new URL(route.request().url()).pathname.split('/').pop()
    const reply=(json:unknown)=>route.fulfill({json})
    switch(path){
      case 'session':return reply({sessionId:'s',csrf:'c'})
      case 'catalog':return reply({version:1,courses:[{...view,title:'Английский A1'}]})
      case 'e-1':return reply(resolved ? {...view,current:null,feedback:{reason:'Верно',criteria:{},credit:[]},
        version:6,allowedActions:['next']} : submitted ? {...view,pendingOperation:'op'} : view)
      case 'resolve':
        submitted=true
        return reply({operationId:'op',state:'accepted',attemptId:'a-1'})
      case 'wait':
        resolved=true
        return reply({cursor:'after',operation:{operationId:'op',state:'confirmed'},enrollmentVersion:6})
      case 'feedback-deliveries':
        assert.equal(route.request().postDataJSON().operationId,'op')
        return reply({deliveryId:'feedback',contentRev:'hash',resultRev:1,nextAction:'next',
          parts:[{kind:'achievement',lang:'ru',text:'Получилось.',start:0,end:11}]})
      case 'progress':
        assert.equal(route.request().headers()['x-course-protocol'],'course.v2')
        return reply({goals:[],attempts:resolved ? [{operationId:'op',state:'confirmed',attemptId:'a-1',
          result:{reason:'Верно',criteria:{},credit:[]},revision:1}] : []})
      case 'lesson':return reply({lessonId:'l',scopeRev:'s',generation:1,mode:'review',modeRev:1,
        role:'Бариста',agentId:'tutor',agents:['tutor'],scenes:[],scope:'role',
        memoryState:'ready',capabilities:{voice:true,memory:true}})
      case 'live-capabilities':return reply({protocols:['course.v1','course.v2'],feedback:true,wait:true,autoSpeak:true})
      case 'live-calls':
        assert.equal(route.request().postDataJSON().protocol,'course.v2')
        return reply({url,callId:'c',ticket:'fixture',expiresAt:'2099-01-01T00:00:00Z'})
      default:throw Error('unexpected endpoint '+path)
    }
  })
  await page.addInitScript(()=>{
    const capturePort = Object.getOwnPropertyDescriptor(AudioWorkletNode.prototype, 'port')!.get!
    Object.defineProperty(AudioWorkletNode.prototype, 'port', {
      get() {
        const port = capturePort.call(this)
        Reflect.set(window, 'micPort', port)
        return port
      },
    })
    const original=AudioBufferSourceNode.prototype.start
    const records:{started:number;stopped?:number}[]=[]
    Object.assign(window,{records})
    AudioBufferSourceNode.prototype.start=function(...args){
      const item:{started:number;stopped?:number}={started:performance.now()}
      records.push(item)
      const stop=this.stop.bind(this)
      this.stop=(...args)=>{item.stopped=performance.now();stop(...args)}
      return original.apply(this,args)
    }
  })
  await page.goto('http://127.0.0.1:19945')
  const click=(name:string)=>page.getByRole('button',{name,exact:true}).click()
  await page.getByText('Английский A1').click()
  await page.getByTestId('auto-speak').waitFor()
  assert.ok(!log.some(e=>e.type==='course.v2.speak'))
  const played=(r:string)=>log.filter(c=>c.type==='course.v2.played'&&c.requestId===r)
    .reduce((n,c)=>c.type==='course.v2.played'?n+c.playedSamples:n,0)
  const speak=async()=>{
    const before=log.length
    await click('Озвучить')
    await page.getByText('Остановить',{exact:true}).waitFor()
    await page.waitForTimeout(30)
    const issued=log.slice(before).find(c=>c.type==='course.v2.speak')
    assert(issued?.type==='course.v2.speak')
    assert.equal(issued.contentRev,view.current.digest)
    assert.equal(issued.deliveryId,view.current.deliveryId)
    const {requestId,deliveryId}=issued
    const address={requestId,playbackId:'p'+requestId}
    const end=()=>emit({type:'course.v2.audioEnd',...address})
    const audio=()=>{
      emit({type:'course.v2.speaking',...address})
      for(let segment=0;segment<3;segment++)emit({type:'course.v2.audio',...address,deliveryId,
        segment,pcm,sampleRate:24000,spanStart:0,spanEnd:segment===2?15:0})
    }
    return {requestId,audio,end,voice:issued.voice}
  }
  const stopped=async(r:string)=>{
    await page.waitForTimeout(25)
    assert.equal(log.filter(c=>c.type==='course.v2.stop'&&c.requestId===r).length,1)
  }
  const early=await speak()
  await click('Остановить')
  await stopped(early.requestId)
  early.audio()
  early.end()
  await page.waitForTimeout(50)
  assert.equal(played(early.requestId),0)
  const count=()=>page.evaluate(()=>Reflect.get(window,'records').length)
  assert.equal(await count(),0)
  const phase=[]
  for(const ms of [80,315,540]){
    const current=await speak()
    const prev=await count()
    current.audio()
    early.end()
    await page.waitForFunction(n=>Reflect.get(window,'records').length===n+3,prev)
    await page.waitForTimeout(ms)
    const elapsed=await page.evaluate(()=>{
      const start=performance.now()
      const button=[...document.querySelectorAll('button')].find(x=>x.textContent?.trim()==='Остановить')!
      button.click()
      return Reflect.get(window,'records').at(-1).stopped-start
    })
    await stopped(current.requestId)
    const prefix=played(current.requestId)
    assert(prefix>0&&prefix<14400)
    assert(elapsed>=0&&elapsed<300)
    phase.push({ms,prefix,elapsed})
    current.end()
  }
  await page.getByText('Настройки',{exact:true}).click()
  await page.locator('select').filter({has:page.locator('option[value=ru]')}).selectOption('ru')
  await page.getByText('Настройки',{exact:true}).click()
  for(let n=0;n<2;n++){
    const current=await speak()
    assert.equal(current.voice,'ru')
    current.audio()
    early.end()
    current.end()
    await page.getByText('Озвучить',{exact:true}).waitFor()
    await page.waitForTimeout(25)
    assert.equal(played(current.requestId),14400)
  }
  const ids=log.flatMap(e=>e.type==='course.v2.speak'?[e.requestId]:[])
  assert.equal(new Set(ids).size,6)
  assert(!log.some(e=>e.type==='course.v2.mute'))
  await page.getByTestId('auto-speak').click()
  const reading=await speak()
  reading.audio()
  await click('Говорить')
  await page.getByText('Выключить микрофон').waitFor()
  await stopped(reading.requestId)
  const noisy=await speak()
  const before=await count()
  noisy.audio()
  await page.waitForFunction(n=>Reflect.get(window,'records').length===n+3,before)
  await page.evaluate(()=>Reflect.get(window,'micPort').dispatchEvent(new MessageEvent('message',{data:{type:'speech'}})))
  await page.waitForTimeout(300)
  await stopped(noisy.requestId)
  noisy.audio()
  noisy.end()
  await page.waitForTimeout(25)
  assert.equal(await count(),before+3)
  const cut=await speak()
  cut.audio()
  await page.waitForFunction(n=>Reflect.get(window,'records').length===n+3,before+3)
  emit!({type:'course.v2.start',turnId:'t'})
  await stopped(cut.requestId)
  cut.end()
  emit!({type:'course.v2.partial',turnId:'t',inputRev:1,text:'Can I have one…'})
  await page.getByText('Can I have one…').waitFor()
  await page.waitForTimeout(1500)
  assert.equal(await page.locator('textarea').inputValue(),'')
  emit!({type:'course.v2.final',turnId:'t',inputRev:2,text:'Can I have one, sorry, two towels?',
    decision:{status:'review',intent:'clarify'}})
  await page.waitForFunction(()=>document.querySelector('textarea')?.value.includes('two towels'))
  // A manual repeat cancels the previous auto candidate. A new utterance owns the next one.
  await page.getByLabel('Ваш ответ').fill('Can I have two towels, please?')
  await click('Отправить')
  await page.getByTestId('teacher-feedback').waitFor()
  await page.getByText('Остановить',{exact:true}).waitFor()
  await page.waitForTimeout(100)
  const feedbackRequests=()=>log.filter(e=>e.type==='course.v2.speak'&&e.deliveryId==='feedback')
  assert.equal(feedbackRequests().length,1)
  await page.getByTestId('auto-speak').click()
  await page.getByTestId('auto-speak').click()
  await page.waitForTimeout(100)
  assert.equal(feedbackRequests().length,1)
  await click('Повторить разбор')
  await page.waitForTimeout(100)
  assert.equal(feedbackRequests().length,2)
  await click('Остановить')
  assert.equal(await page.getByTestId('auto-speak').getAttribute('aria-pressed'),'true')
  const second = await context.newPage()
  second.setDefaultTimeout(4000)
  await second.goto(page.url())
  await second.getByText('Английский A1').click()
  await second.getByTestId('teacher-feedback').waitFor()
  assert.equal(await second.getByTestId('auto-speak').getAttribute('aria-pressed'),'false')
  assert.equal(await page.getByTestId('auto-speak').getAttribute('aria-pressed'),'true')
  assert.equal(feedbackRequests().length,2)
  await second.close()
  await page.reload()
  await page.getByTestId('teacher-feedback').waitFor()
  assert.equal(await page.getByTestId('auto-speak').getAttribute('aria-pressed'),'false')
  assert.equal(feedbackRequests().length,2)
  console.log('Controlled v2 preview: early cancellation, prefix, voice, replay, mic, correction',phase)
}finally{await browser.close();await server.close()}
