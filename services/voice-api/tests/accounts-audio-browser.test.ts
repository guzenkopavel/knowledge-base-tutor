import assert from 'node:assert/strict';
import { once } from 'node:events';
import { mkdtemp, rm } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { fileURLToPath } from 'node:url';
import test from 'node:test';
import { Accounts } from '../src/accounts.ts';
import { readConfig } from '../src/config.ts';
import { createVoiceServer } from '../src/index.ts';

test('network loss and logout in another tab stop the fake microphone and playback',
  {skip:!process.env.PLAYWRIGHT_PATH,timeout:45_000},async t=>{
  const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_PATH!);
  const root=fileURLToPath(new URL('../../../',import.meta.url));
  const directory=await mkdtemp(join(tmpdir(),'voice-accounts-audio-'));
  const accounts=await Accounts.open(directory,['companion']);
  const config=readConfig({VOICE_AUTH_MODE:'password',VOICE_ACCOUNT_DIR:directory,
    VOICE_PROJECT_CONFIG:resolve(root,'projects/voice-demo/project.json'),VOICE_ENGINE:'pipecat',
    STT_PROVIDER:'grok',XAI_API_KEY:'synthetic-key',WAITING_PHRASES_MODE:'off'});
  let opened=0,closed=0;
  const api=createVoiceServer(config,{engine:'pipecat',ready:true,model:null,error:null},{accounts,
    staticRoot:resolve(root,'apps/voice-web/dist'),callDependencies:{
      voice:async()=>{opened++;return {version:3,sendAudio(){},mute(){},close(){closed++;}};},
      speech:async options=>{
        let text='';
        return {append(value){text+=value;},done:Promise.resolve(),close(){},async finish(){
          await options.onAudio({pcm:Buffer.alloc(96_000).toString('base64'),sampleRate:24000,segmentId:0,text});
          options.onSegmentEnd(0,text);
        }};
      },
    }});
  api.server.listen(0,'127.0.0.1');await once(api.server,'listening');
  const address=api.server.address();assert.ok(address&&typeof address==='object');config.PORT=address.port;
  const browser=await chromium.launch({channel:'chrome',headless:true,
    args:['--use-fake-device-for-media-stream','--use-fake-ui-for-media-stream','--autoplay-policy=no-user-gesture-required']});
  t.after(async()=>{await browser.close();await api.close();await rm(directory,{recursive:true,force:true});});
  const context=await browser.newContext({permissions:['microphone']});context.setDefaultTimeout(5000);
  await context.addInitScript(()=>{
    const observed={tracks:[] as MediaStreamTrack[],contexts:[] as AudioContext[],sources:0};
    (window as unknown as {testVoiceAudio:typeof observed}).testVoiceAudio=observed;
    const getMedia=navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
    navigator.mediaDevices.getUserMedia=async constraints=>{
      const stream=await getMedia(constraints);observed.tracks.push(...stream.getTracks());return stream;
    };
    const resume=AudioContext.prototype.resume;
    AudioContext.prototype.resume=function(){if(!observed.contexts.includes(this))observed.contexts.push(this);return resume.call(this);};
    const createSource=AudioContext.prototype.createBufferSource;
    AudioContext.prototype.createBufferSource=function(){observed.sources++;return createSource.call(this);};
  });
  const page=await context.newPage();await page.goto(`http://127.0.0.1:${address.port}`);
  await page.getByRole('button',{name:'Создать аккаунт'}).click();
  await page.getByLabel('Логин').fill('alice');await page.getByLabel('Пароль').fill('synthetic-password-one');
  await page.getByRole('button',{name:'Создать аккаунт',exact:true}).click();
  await page.locator('.account-bar').getByText('alice').waitFor();
  const tab=await context.newPage();await tab.goto(`http://127.0.0.1:${address.port}`);
  await tab.locator('.account-bar').getByText('alice').waitFor();
  const start=async(expected:number)=>{
    await page.getByText('Локальный сервис подключён').waitFor();
    await page.getByRole('button',{name:'Начать разговор'}).click();
    await page.waitForFunction((count:number)=>{
      const audio=(window as any).testVoiceAudio;
      return audio.tracks.length>=count&&audio.tracks.some((track:MediaStreamTrack)=>track.readyState==='live')&&
        audio.contexts.some((context:AudioContext)=>context.state==='running')&&audio.sources>=count;
    },expected);
  };
  const stopped=async()=>{
    await page.waitForFunction(()=>{
      const audio=(window as any).testVoiceAudio;
      return audio.tracks.length>0&&audio.tracks.every((track:MediaStreamTrack)=>track.readyState==='ended')&&
        audio.contexts.length>0&&audio.contexts.every((context:AudioContext)=>context.state==='closed');
    });
  };
  await start(1);
  await context.setOffline(true);
  await page.getByRole('heading',{name:'Войти в Голос'}).waitFor();
  await tab.getByRole('heading',{name:'Войти в Голос'}).waitFor();await stopped();
  let failedFirstCheck=false,retriedCheck=false;
  await tab.route('**/api/auth/session',async(route:any)=>{
    if(!failedFirstCheck){failedFirstCheck=true;await route.abort('failed');return;}
    retriedCheck=true;await route.continue();
  });
  await context.setOffline(false);
  await page.locator('.account-bar').getByText('alice').waitFor();
  await tab.locator('.account-bar').getByText('alice').waitFor();
  assert.ok(failedFirstCheck&&retriedCheck,'reconnection retries a transient failed session check');
  await start(2);
  await tab.getByRole('button',{name:'Выйти'}).click();
  await page.getByRole('heading',{name:'Войти в Голос'}).waitFor();await stopped();
  const deadline=Date.now()+5000;while(closed<opened&&Date.now()<deadline)await delay(20);
  assert.ok(opened>=2&&closed===opened,'logout must close every server-side speech session for this login');
});
