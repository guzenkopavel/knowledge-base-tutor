/** Offline-only browser proof for the AT-04 output observer. */
import test from 'node:test'
import assert from 'node:assert/strict'
import { existsSync } from 'node:fs'
import { chromium } from 'playwright'
import { qualityCaptureScript } from './latency-quality.ts'

test('real output cursor binds each scheduled buffer to its playback', async t => {
  const path = process.env.PLAYWRIGHT_CHROME_PATH ||
    (process.platform === 'darwin' ? '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' : '')
  if (!path || !existsSync(path)) { t.skip('Local Chrome unavailable'); return }
  const browser = await chromium.launch({executablePath:path, args:[
    '--autoplay-policy=no-user-gesture-required','--disable-background-networking','--no-first-run']})
  try {
    const page = await browser.newPage()
    const pcm = new Int16Array(2400)
    for (let i=0;i<pcm.length;i++) pcm[i] = Math.round(3000*Math.sin(2*Math.PI*220*i/24000))
    const encoded = Buffer.from(pcm.buffer).toString('base64')
    const cursors:string[] = []
    await page.routeWebSocket('ws://127.0.0.1:38452/course.v2', socket => {
      socket.onMessage(raw => {
        const e = JSON.parse(raw.toString())
        if (e.type === 'course.v2.speak') {
          for (let segment=0;segment<3;segment++)
            socket.send(JSON.stringify({type:'course.v2.audio',requestId:e.requestId,
              deliveryId:e.deliveryId,playbackId:'p'+e.requestId,segment,sampleRate:24000,pcm:encoded}))
          socket.send(JSON.stringify({type:'course.v2.audioEnd',requestId:e.requestId,playbackId:'p'+e.requestId}))
        } else if (e.type === 'course.v2.played' && e.playedSamples === 2400)
          cursors.push(e.requestId+':'+e.segment)
      })
    })
    await page.addInitScript({content:qualityCaptureScript})
    await page.goto('data:text/html,<button id="start">Start</button><button id="again">Again</button>')
    await page.addScriptTag({content:`
      let ctx, socket, next=0, index=0, segment=0
      const parts=[]
      const send=e=>socket.send(JSON.stringify(e))
      const report=()=>{
        const clock=ctx.getOutputTimestamp().contextTime || 0
        while(segment<parts.length) {
          const part=parts[segment]
          const n=Math.max(0,Math.min(part.length,Math.floor((clock-part.start)*24000)))
          if(n>0) send({type:'course.v2.played',requestId:part.request,
            playbackId:'p'+part.request,segment:part.segment,playedSamples:n})
          if(n<part.length) break
          segment++
        }
      }
      document.querySelector('#start').onclick=()=>{
        ctx=new AudioContext()
        socket=new WebSocket('ws://127.0.0.1:38452/course.v2')
        socket.onopen=()=>send({type:'course.v2.speak',requestId:'1',deliveryId:'d'})
        socket.onmessage=event=>{
          const e=JSON.parse(event.data)
          if(e.type!=='course.v2.audio') return
          const bytes=Uint8Array.from(atob(e.pcm),c=>c.charCodeAt(0))
          const pcm=new Int16Array(bytes.buffer)
          const buffer=ctx.createBuffer(1,pcm.length,24000), channel=buffer.getChannelData(0)
          for(let i=0;i<pcm.length;i++)channel[i]=pcm[i]/32768
          const source=ctx.createBufferSource()
          source.buffer=buffer
          source.connect(ctx.destination)
          const start=Math.max(next,ctx.currentTime+.03)
          parts.push({start,length:pcm.length,request:e.requestId,segment:e.segment})
          source.start(start)
          next=start+buffer.duration
        }
        setInterval(report,20)
      }
      document.querySelector('#again').onclick=()=>send({type:'course.v2.speak',requestId:'2',deliveryId:'d'})
    `})
    await page.getByRole('button',{name:'Start'}).click()
    await page.waitForFunction(()=>Reflect.get(window,'qualityCapture').completed===1,undefined,{timeout:10000})
    const first = await page.evaluate(()=>Reflect.get(window,'qualitySnapshot')())
    assert(first.complete && first.sound && first.segments.length===3)
    assert(first.segments.every((s:{played:number;samples:number})=>s.played===s.samples))
    await page.getByRole('button',{name:'Again'}).click()
    await page.waitForFunction(()=>Reflect.get(window,'qualityCapture').completed===2,undefined,{timeout:10000})
    const second = await page.evaluate(()=>Reflect.get(window,'qualitySnapshot')())
    assert(second.complete && second.sound && second.segments.length===3)
    assert.notEqual(first.segments[0].playback,second.segments[0].playback)
    assert.equal(new Set(cursors).size,6)
  } finally { await browser.close() }
})
