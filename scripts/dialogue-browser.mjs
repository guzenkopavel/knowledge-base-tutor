// Run one bounded batch against a local demo. Supply the installed Playwright path in PLAYWRIGHT_PATH.
import {createRequire} from 'node:module';
import fs from 'node:fs';
import {createHash} from 'node:crypto';
const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_PATH||'playwright');
const calibrate=process.argv[7]==='--calibrate';
const root='output/playwright/dialogue'+(calibrate?'/calibration':'');
const controls=JSON.parse(fs.readFileSync(root+'/controls.json'));
const [port,label,series='1',count='1',first='1']=process.argv.slice(2);
if(calibrate&&(!/^[12]$/.test(series)||count!=='6'||first!=='1'))throw Error('calibration requires one full six-turn control');
if(!/^\d+$/.test(port)||!/^[-\w]+$/.test(label)||!/^([123]|123|231|312)$/.test(series)||!/^([1-8])$/.test(count)||!/^([1-8])$/.test(first)||+first + +count>9)throw Error('port label series count first');
const url='http://127.0.0.1:'+port;
const dir=root+'/'+label;
fs.mkdirSync(dir);
const browser=await chromium.launch({channel:'chrome',headless:true,args:['--autoplay-policy=no-user-gesture-required']});
const until=Date.now()+600000;
try{
 const sessions=await Promise.all([...series].map(async id=>{
  const page=await browser.newPage();
  await page.addInitScript(()=>{
   localStorage.setItem('voice.persona.voice-demo','tatiana');
   window.timing=[];
   const Native=window.WebSocket;
   window.WebSocket=class extends Native{
    constructor(...args){super(...args);this.addEventListener('message',e=>{
     if(typeof e.data!=='string')return;
     const m=JSON.parse(e.data);
     if(m.type==='call_info')window.call=m.callId;
     if(m.type==='error')window.err=m.component||'call';
     if(m.type==='state')window.phase=m.state;
    })}
    send(raw){
     if(typeof raw==='string'){
      const m=JSON.parse(raw);
      if(m.type==='playback_done')window.done=m.turnId;
      if(m.type==='diagnostic'&&['playback.started','playback.segment_played'].includes(m.name)){
       const {turnId,segmentId,measurementDelayMs=0}=m.detail;
       window.timing.push({turnId,segmentId,name:m.name,at:performance.now()-measurementDelayMs});
      }
     }
     super.send(raw)
    }
   };
   const connect=AudioNode.prototype.connect;
   AudioNode.prototype.connect=function(destination,...rest){
    if(this instanceof GainNode&&destination===this.context.destination&&this.gain.value===1&&!window.rec){
     const out=this.context.createMediaStreamDestination();connect.call(this,out);
     const rec=window.rec=new MediaRecorder(out.stream);
     const chunks=[];rec.ondataavailable=event=>chunks.push(event.data);
     window.finishAudio=()=>new Promise(resolve=>{rec.onstop=async()=>{
      const reader=new FileReader();reader.onload=()=>resolve(reader.result.split(',')[1]);reader.readAsDataURL(new Blob(chunks))
     };rec.stop()});
     window.recordAt=performance.now();rec.start();
    }
    return connect.call(this,destination,...rest);
   };
   navigator.mediaDevices.getUserMedia=async()=>{
    const ctx=new AudioContext({sampleRate:24000});await ctx.resume();
    const mic=ctx.createMediaStreamDestination();
    window.speak=async encoded=>{
     const src=ctx.createBufferSource();
     src.buffer=await ctx.decodeAudioData(Uint8Array.from(atob(encoded),c=>c.charCodeAt(0)).buffer);
     src.connect(mic);src.start();
     return {done:window.done,time:performance.now(),duration:src.buffer.duration};
    };
    return mic.stream;
   };
  });
  await page.goto(url);
  await page.getByRole('button',{name:'Настройки'}).click();
  await page.locator('#persona').selectOption('tatiana');
  await page.getByRole('button',{name:'Закрыть настройки'}).click();
  // Synchronize test speech, stagger cold greetings competing for the single TTS slot.
  await page.waitForTimeout(series.indexOf(id)*2300);
  await page.getByRole('button',{name:'Начать разговор'}).click();
  return {id,page};
 }));
 const wait=async({page},after)=>{
  await page.waitForFunction(n=>window.err||(window.done>n&&window.phase==='listening'),after,{timeout:Math.min(65000,Math.max(1,until-Date.now()))});
  if(await page.evaluate(()=>window.err))throw Error('browser call error');
 };
 const logs=[];
 try{
  await Promise.all(sessions.map(s=>wait(s,0)));
  for(let turn=+first;turn<+first + +count;turn++){
   const pending=await Promise.all(sessions.map(async s=>{
    const key=s.id+'-'+turn;
    const input=fs.readFileSync(root+'/'+key+'.wav');
    if(createHash('sha256').update(input.subarray(44)).digest('hex')!==controls.find(x=>x.id===key).sha256)throw Error('control changed');
    const start=await s.page.evaluate(data=>window.speak(data),input.toString('base64'));
    logs.push({key,...start});
    return {...s,start};
   }));
   const results=await Promise.allSettled(pending.map(async s=>{
    await s.page.waitForTimeout(s.start.duration*1000);
    await wait(s,s.start.done);
   }));
   const failed=results.find(r=>r.status==='rejected');if(failed)throw failed.reason;
  }
 }finally{
  fs.writeFileSync(dir+'/inputs.json',JSON.stringify(logs));
  await Promise.all(sessions.map(async({id,page})=>{
   const call=await page.evaluate(()=>window.call);
   const audio=await page.evaluate(()=>window.finishAudio?.());
   await page.getByRole('button',{name:'Завершить'}).click({timeout:1500}).catch(()=>{});
   if(audio)fs.writeFileSync(dir+'/'+id+'.webm',Buffer.from(audio,'base64'));
   fs.writeFileSync(dir+'/'+id+'.timing.json',JSON.stringify(await page.evaluate(()=>({recordAt:window.recordAt,events:window.timing}))));
   if(!call)return;
   const data=await (await page.request.get(url+'/api/diagnostics/'+call)).json();
   fs.writeFileSync(dir+'/'+id+'.json',JSON.stringify(data.turnsV1??{},null,2));
   const stages=data.events.filter(e=>/^(tts\.(failure|budget|headers|segment_done|request)|playback\.(done|segment_played)|voice\.version|turn\.interrupt|audio\.segment_sent|error|latency\.first_.*)$/.test(e.event))
    .map(({atMs,event,detail})=>({atMs,event,...Object.fromEntries(Object.entries(detail).filter(([k,v])=>(k==='reason'&&typeof v==='string'&&/^[a-z_]{1,32}$/.test(v))||typeof v==='number'&&['version','turnId','segmentId','bytes','durationMs','value','status'].includes(k)))}));
   fs.writeFileSync(dir+'/'+id+'.stages.json',JSON.stringify(stages));
   console.log(id,Boolean(audio),data.turnsV1?.turns?.length,data.events?.filter(e=>e.event==='error').length);
  }));
 }
}finally{await browser.close()}
