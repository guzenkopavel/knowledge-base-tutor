import assert from 'node:assert/strict';
import test, { type TestContext } from 'node:test';
import { setImmediate, setTimeout as delay } from 'node:timers/promises';
import { CallSession, type CallDependencies } from '../src/call.ts';
import { readConfig } from '../src/config.ts';
import { phraseText } from '../src/waiting-phrases.ts';
import type { ServerEvent } from '@voice/voice-protocol';

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (err: Error) => void;
  const promise = new Promise<T>((res, rej) => {resolve=res; reject=rej;});
  return {promise,resolve,reject};
}
type Decision = Awaited<ReturnType<CallDependencies['decision']>>;
const choice = (action: Decision['choice'], confidence=1): Decision =>
  ({type:'choice',choice:action,confidence,cost:0.00002});

async function session(t: TestContext, mode: 'off'|'shadow'|'active', clipMs=100, reactionPack?: CallDependencies['reactionPack'], firstPcm?: Promise<void>) {
  t.mock.timers.enable({apis:['setTimeout']});
  const events: ServerEvent[]=[];
  const models: ReturnType<typeof deferred<{role:'assistant';content:string}>>[]=[];
  const decisions: ReturnType<typeof deferred<Decision>>[]=[];
  const signals: AbortSignal[]=[];
  const call=new CallSession(readConfig({
    VOICE_ENGINE:'legacy',DEEPGRAM_API_KEY:'test',TTS_PROVIDER:'yandex',YANDEX_API_KEY:'test',
    JEV_MODE:mode,OPENROUTER_API_KEY:'test',
  }), event=>events.push(event),()=>{},{
    reactionPack,
    stt:async()=>({sendAudio(){},close(){}}),
    llm:{chat:async()=>{const job=deferred<{role:'assistant';content:string}>();models.push(job);return job.promise;}},
    decision:async(_key,_context,signal)=>{
      assert.equal(models.length,decisions.length+1, 'main model already started');
      const job=deferred<Decision>();decisions.push(job);signals.push(signal);return job.promise;
    },
    phrases:{get:kind=>{
      const text=phraseText[kind];
      const bytes=kind==='generic'?clipMs*48:48;
      return {text,chunks:[{pcm:Buffer.alloc(bytes,1).toString('base64'),sampleRate:24000,segmentId:0,text}]};
    }},
    speech:async options=>{
      let text='';
      const finish=async()=>{
        await firstPcm;
        await options.onAudio({pcm:'AQA=',sampleRate:24000,segmentId:0,text});
        options.onSegmentEnd(0,text);
      };
      return {append:value=>{text+=value;},finish,done:Promise.resolve(),close(){}};
    },
  });
  t.after(()=>call.end('test'));
  await call.start({mode:'voice',sampleRate:24000,greeting:phraseText.greeting,playbackFlowControl:true});
  call.playbackDone(call.diagnosticContext.turnId);
  events.length=0;
  const clips=()=>events.filter(e=>e.type==='audio'&&e.segmentId===-1);
  return {call,events,decisions,models,signals,clips};
}

for (const [mode, decision, at700, at1200] of [
  ['active',choice('quiet'),0,0],['shadow',choice('quiet'),0,1],
  ['active',choice('generic'),1,1],['active',choice('quiet',0.4),0,1],
  ['active',null,0,1],['off',null,0,1],
] as const) {
  test(mode+' reaction '+JSON.stringify(decision), async t=>{
    const f=await session(t,mode);
    const pending=f.call.text('Как устроена радуга?');
    if(mode==='off')assert.equal(f.decisions.length,0);
    else if(decision)f.decisions[0].resolve(decision);
    else f.decisions[0].reject(new Error('unavailable'));
    await setImmediate();
    t.mock.timers.tick(700);await setImmediate();assert.equal(f.clips().length,at700);
    t.mock.timers.tick(500);await setImmediate();assert.equal(f.clips().length,at1200);
    f.models[0].resolve({role:'assistant',content:'Ответ.'});await pending;
    assert.ok(f.events.some(e=>e.type==='audio_end'));
  });
}

test('a late decision cannot add a clip after the answer or interfere with the next turn',async t=>{
  const f=await session(t,'active');
  const first=f.call.text('Первый вопрос');
  f.models[0].resolve({role:'assistant',content:'Первый ответ.'});await first;
  assert.ok(f.signals[0].aborted);
  const second=f.call.text('Второй вопрос');
  f.decisions[1].resolve(choice('quiet'));
  f.decisions[0].resolve(choice('generic'));
  await setImmediate();t.mock.timers.tick(1500);await setImmediate();
  assert.equal(f.clips().length,0);
  f.models[1].resolve({role:'assistant',content:'Второй ответ.'});await second;
});

test('a stop takes the floor locally during pending GLM and Jev work',async t=>{
  const f=await session(t,'active');
  const first=f.call.text('Объясни подробно');
  await f.call.text('Стоп, дай я поясню.');
  assert.equal(f.models.length,1);assert.equal(f.decisions.length,1);assert.ok(f.signals[0].aborted);
  f.decisions[0].resolve(choice('generic'));f.models[0].resolve({role:'assistant',content:'Устаревший ответ.'});
  await first;t.mock.timers.tick(2000);await setImmediate();
  assert.ok(f.events.some(e=>e.type==='conversation'&&e.status==='waiting'));
  assert.ok(!f.events.some(e=>e.type==='audio'));
});

test('an unresponsive Jev permits the ordinary timer and never holds the main answer',async t=>{
  const f=await session(t,'active');
  const pending=f.call.text('Вопрос');
  t.mock.timers.tick(1200);await setImmediate();assert.equal(f.clips().length,1);
  f.models[0].resolve({role:'assistant',content:'Ответ.'});await pending;
  assert.ok(f.signals[0].aborted);
  f.decisions[0].resolve(choice('generic'));await setImmediate();
  assert.equal(f.clips().length,1);
});

test('the actual network deadline aborts only Jev and ignores a late success',async t=>{
  const f=await session(t,'active');
  const pending=f.call.text('Подробный вопрос');
  await delay(1150);
  assert.equal(f.signals[0].reason?.name,'TimeoutError');
  f.decisions[0].resolve(choice('quiet'));
  await setImmediate();t.mock.timers.tick(1200);await setImmediate();
  assert.equal(f.clips().length,1);
  f.models[0].resolve({role:'assistant',content:'Ответ.'});await pending;
  assert.ok(f.events.some(e=>e.type==='audio_end'));
});

test('a reaction already writing through a full playback window finishes before main audio',async t=>{
  const f=await session(t,'active',6000);
  const pending=f.call.text('Сравни варианты');
  f.decisions[0].resolve(choice('generic'));await setImmediate();
  t.mock.timers.tick(700);await setImmediate();
  const id=f.call.diagnosticContext.turnId;
  f.models[0].resolve({role:'assistant',content:'Ответ.'});await setImmediate();
  assert.ok(f.clips().length>0);
  assert.ok(!f.events.some(e=>e.type==='audio'&&e.segmentId===0));
  f.call.playbackProgress(id,5000);await pending;
  const boundary=f.events.findIndex(e=>e.type==='segment_end'&&e.segmentId===-1);
  assert.ok(boundary>=0 && f.events.findIndex(e=>e.type==='audio'&&e.segmentId===0)>boundary);
});

test('Vosk repair of the spoken stop command yields locally; an actual new question still starts GLM',async t=>{
  const f=await session(t,'active');
  await f.call.text('стоп да я пояснил');
  assert.equal(f.models.length,0);
  assert.ok(f.events.some(e=>e.type==='conversation'&&e.status==='waiting'));
  const next=f.call.text('Стоп, а почему снег белый?');
  assert.equal(f.models.length,1);
  f.models[0].resolve({role:'assistant',content:'Из-за рассеяния света.'});await next;
});

test('a selected clip plays first and partially heard speech counts towards the cooldown',async t=>{
  const text='Посмотрим, в чём разница.';
  const pack=[{id:'compare', text, when:'Сравнение', audio:{text,pcm:Buffer.alloc(4800).toString('base64'),sampleRate:24000,segmentId:-1}}];
  const f=await session(t,'active',100,pack);
  const turn=f.call.text('Сравни два способа');
  f.decisions[0].resolve({...choice('compare',.54),suitability:.94});
  await setImmediate();t.mock.timers.tick(1300);await setImmediate();
  assert.equal(f.clips().length,1);
  assert.ok(f.events.some(e=>e.type==='audio'&&e.segmentId===-1&&e.text===text));
  const id=f.call.diagnosticContext.turnId;
  f.call.playbackProgress(id,35);
  f.models[0].resolve({role:'assistant',content:'Ответ.'});await turn;
  const next=f.call.text('Ещё сравнение');
  t.mock.timers.tick(1800);await setImmediate();
  assert.equal(f.decisions.length,1);assert.equal(f.clips().length,1);
  f.models[1].resolve({role:'assistant',content:'Следующий ответ.'});await next;
});

test('no recorded choices still allows a prompt main answer without a generic insertion',async t=>{
  const f=await session(t,'active',100,[]);
  const turn=f.call.text('Сравни два варианта');
  t.mock.timers.tick(2400);await setImmediate();
  assert.equal(f.decisions.length,0);assert.equal(f.clips().length,0);
  f.models[0].resolve({role:'assistant',content:'Ответ.'});await turn;
});

const neutral = {id:'think',text:'Дай секунду подумать.',when:'Открытый вопрос',waitingFallback:true as const,
  audio:{text:'Дай секунду подумать.',pcm:'AQA=',sampleRate:24000,segmentId:-1}};
test('when whole-answer synthesis is underway, a matching late recording is skipped even before first PCM', async t => {
  const pcm=deferred<void>();
  const f=await session(t,'active',100,[neutral],pcm.promise);
  const turn=f.call.text('Расскажи историю.');
  const answer='Хм, дай секунду подумать. История началась весной.';
  f.models[0].resolve({role:'assistant',content:answer});await setImmediate();
  f.decisions[0].resolve({...choice('think'),suitability:1});await setImmediate();
  t.mock.timers.tick(750);await setImmediate();
  assert.equal(f.clips().length,0);
  pcm.resolve();await turn;
  assert.deepEqual(f.events.flatMap(e=>e.type==='audio'?[e.text]:[]),[answer]);
});
test('a late ну слушай recording does not repeat the shorter GLM opening or change the answer', async t => {
  const text='Ну, слушай.';
  const pack=[{id:'story',text,when:'История',audio:{text,pcm:'AQA=',sampleRate:24000,segmentId:-1}}];
  const pcm=deferred<void>();
  const f=await session(t,'active',100,pack,pcm.promise);
  const turn=f.call.text('Расскажи историю.');
  const answer='Слушай, давай расскажу. История началась весной.';
  f.models[0].resolve({role:'assistant',content:answer});await setImmediate();
  f.decisions[0].resolve({...choice('story'),suitability:1});await setImmediate();
  t.mock.timers.tick(750);await setImmediate();
  assert.equal(f.clips().length,0);
  pcm.resolve();await turn;
  assert.deepEqual(f.events.flatMap(e=>e.type==='audio'?[e.text]:[]),[answer]);
});
for (const outcome of ['slow','unavailable','quiet','uncertain','fast_main','stop','sensitive','shadow'] as const) {
  test('local waiting recording respects the turn and Jev decision: ' + outcome, async t => {
    const f = await session(t, outcome === 'shadow' ? 'shadow' : 'active', 100, [neutral]);
    const turn = f.call.text(outcome === 'sensitive' ? 'Мне сейчас страшно' : 'Расскажи о полярных звёздах.');
    if (outcome === 'quiet') f.decisions[0].resolve({...choice('quiet'),suitability:1});
    if (outcome === 'uncertain') f.decisions[0].resolve({...choice('think',.1),suitability:.1});
    if (outcome === 'unavailable') f.decisions[0].reject(new Error('offline'));
    if (outcome === 'stop') await f.call.text('Стоп');
    if (outcome === 'fast_main') { f.models[0].resolve({role:'assistant',content:'Ответ.'}); await turn; }
    await setImmediate();
    t.mock.timers.tick(1300); await setImmediate();
    const sent = outcome === 'slow' || outcome === 'unavailable';
    assert.equal(f.clips().length, sent ? 1 : 0);
    if (sent) {
      const clip = f.clips()[0];
      assert.equal(clip.type === 'audio' && clip.text, neutral.text);
      f.call.played(f.call.diagnosticContext.turnId, -1);
    }
    f.decisions[0].resolve({...choice('think'),suitability:1});
    f.models[0].resolve({role:'assistant',content:'Ответ.'}); await turn;
    await setImmediate(); t.mock.timers.tick(1000); await setImmediate();
    assert.equal(f.clips().length, sent ? 1 : 0);
    if (sent) {
      const next = f.call.text('Ещё один вопрос.');
      assert.equal(f.decisions.length,1, 'heard fallback is on cooldown');
      f.models[1].resolve({role:'assistant',content:'Следующий ответ.'}); await next;
    }
  });
}

test('expressive clip can win after GLM text and before first main PCM',async t=>{
  const firstPcm=deferred<void>();
  const text='Хм.';
  const pack=[{id:'hmm',text,delivery:'thoughtful',when:'Curious observation',audio:{text,pcm:'AQA=',sampleRate:24000,segmentId:-1}}];
  const f=await session(t,'active',100,pack,firstPcm.promise);
  const turn=f.call.text('Занятное наблюдение.');
  f.models[0].resolve({role:'assistant',content:'Ответ.'});
  await setImmediate();
  assert.ok(!f.signals[0].aborted);
  f.decisions[0].resolve({...choice('hmm',.81),suitability:.62});
  await setImmediate();t.mock.timers.tick(850);await setImmediate();
  assert.equal(f.clips().length,1);
  firstPcm.resolve();await turn;
  const ids=f.events.flatMap(e=>e.type==='audio'?[e.segmentId]:[]);
  assert.deepEqual(ids,[-1,0]);
  const next=f.call.text('Что дальше?');
  f.models[1].resolve({role:'assistant',content:'Сразу отвечаю.'});
  await next;
  f.decisions[1].resolve({...choice('hmm'),suitability:.98});
  await setImmediate();t.mock.timers.tick(900);await setImmediate();
  assert.equal(f.clips().length,1);
});
