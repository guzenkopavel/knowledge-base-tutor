import assert from 'node:assert/strict';
import { setImmediate, setTimeout } from 'node:timers/promises';
import test, { type TestContext } from 'node:test';
import { CallSession, type CallDependencies } from '../src/call.ts';
import { readConfig } from '../src/config.ts';
import { createOpenRouterTalker, createTalker } from '../src/providers/talker.ts';
import { phraseText } from '../src/waiting-phrases.ts';
import { createVoiceBehavior } from '../src/voice-behavior.ts';
import { serverEventSchema, type ServerEvent } from '@voice/voice-protocol';
import {talkerEnabled,talkerEligible,talkerScope} from '../src/talker-reply.ts';
import { CallJournal } from '../src/diagnostics.ts';

const local = 'Привет! Рада тебя слышать.';
const cloud = 'Ответ облачной модели.';

async function session(t: TestContext, talkerReply: CallDependencies['talkerReply'], mode = 'pilot',
  options: Pick<Partial<CallDependencies>, 'decision'|'reactionPack'|'readTurn'> & { tatiana?: boolean; beforeReasonerText?: (signal?: AbortSignal) => Promise<void>; sessionMode?: 'voice'|'text'; onReasonerRequest?: (messages: Array<{role: string; content: string}>) => void } = {}) {
  const events: ServerEvent[] = [];
  const journal = new CallJournal({});
  let reasonerCalls = 0, talkerCalls = 0;
  const config = readConfig({
    VOICE_ENGINE: 'legacy', DEEPGRAM_API_KEY: 'test', TTS_PROVIDER: 'yandex', YANDEX_API_KEY: 'test',
    LLM_PROVIDER: 'openrouter', OPENROUTER_LLM_MODEL: 'z-ai/glm-5.3-flash', OPENROUTER_API_KEY: 'test', VOICE_TALKER_MODE: mode, OPENROUTER_TALKER_MODEL:'qwen/qwen3.5-9b',
    ...(options.tatiana&&{VOICE_ENGINE:'pipecat',TTS_PROVIDER:'mistral',STT_PROVIDER:'grok',MISTRAL_TTS_VOICE:'voice_3132',
      MISTRAL_API_KEY:'test',XAI_API_KEY:'test',VOICE_TALKER_SOCIAL:'1'}),
    JEV_MODE: options.reactionPack ? 'active' : 'off',
  });
  if (options.reactionPack) config.VOICE_BEHAVIOR = createVoiceBehavior({
    instructions: config.ASSISTANT_INSTRUCTIONS, behavior: { version: 1, allowedReactions: ['thinking'] },
    voice: { provider: 'yandex', model: 'test', voice: 'test', language: 'ru' },
  });
  const call = new CallSession(config, event => { events.push(event); journal.server(event); }, () => {}, {
    voice:async()=>({version:3,sendAudio(){},close(){},mute(){}}),
    stt: async () => ({ sendAudio() {}, close() {} }),
    phrases: { get: kind => kind === 'greeting' ? { text: phraseText.greeting, chunks: [] } : undefined },
    llm: { async chat(messages, _tools, signal, onText) {
      reasonerCalls++;
      options.onReasonerRequest?.(messages.map(({role, content}) => ({role, content})));
      await options.beforeReasonerText?.(signal);
      onText?.(cloud);
      return { role: 'assistant', content: cloud };
    } },
    talkerReply: async (...args) => { talkerCalls++; return talkerReply(...args); },
    readTurn: options.readTurn,
    reactionPack: options.reactionPack,
    decision: options.decision ?? (async () => ({ type: 'choice', choice: 'quiet', confidence: 1, suitability: 1, cost: undefined })),
    speech: async options => {
      let text = '';
      return {
        append(value) { text += value; },
        done: Promise.resolve(), close() {},
        async finish() {
          await options.onAudio({ pcm: 'AQA=', sampleRate: 24000, segmentId: 0, text });
          options.onSegmentEnd(0, text);
        },
      };
    },
  }, (event, detail) => journal.record('server', event, detail));
  t.after(() => call.end('test'));
  await call.start({ mode: options.sessionMode ?? 'voice', sampleRate: 24000, greeting: phraseText.greeting, playbackTelemetry: 1 });
  call.playbackDone(call.diagnosticContext.turnId);
  events.length = 0;
  return { call, events, journal, counts: () => [talkerCalls, reasonerCalls],
    audio: () => events.flatMap(e => e.type === 'audio' && e.segmentId === 0 ? [e.text] : []),
    reactions: () => events.flatMap(e => e.type === 'audio' && e.segmentId === -1 ? [e.text] : []),
    transcripts: () => events.flatMap(e => e.type === 'transcript' ? [e.text] : []) };
}

test('model attribution follows the accepted route and voice questions use only confirmed playback', async t => {
  let acceptTalker = true;
  const s = await session(t, async () => acceptTalker ? local : 'DEFER', 'openrouter', { beforeReasonerText: () => setImmediate() });
  await s.call.text('Кто сейчас говорил?');
  assert.match(s.audio().at(-1)!, /Пока нет подтверждённого ответа модели/);
  assert.deepEqual(s.counts(), [0, 0]);

  await s.call.text('Привет!');
  const talkerTurn = s.call.diagnosticContext.turnId;
  s.call.playbackCursor({ type: 'playback_cursor', seq: 1,
    source: { kind: 'reply', turnId: talkerTurn, segmentId: 0 }, playedSamples: 1, sampleRate: 24000, reason: 'pause' });

  acceptTalker = false;
  await s.call.text('Спасибо.');
  const unplayedTurn = s.call.diagnosticContext.turnId;
  s.call.played(unplayedTurn, -1);
  await s.call.text('Это сейчас какая модель говорила?');
  assert.match(s.audio().at(-1)!, /Qwen/);
  s.call.played(unplayedTurn, 0);

  await s.call.text('Расскажи о квантовой физике.');
  const glmTurn = s.call.diagnosticContext.turnId;
  s.call.played(glmTurn, 0);
  await s.call.text('Кто сейчас говорил?');
  assert.match(s.audio().at(-1)!, /GLM/);
  assert.deepEqual(s.counts(), [2, 3]);

  const replies = s.events.map(event => serverEventSchema.parse(event))
    .filter(event => event.type === 'transcript' && event.role === 'assistant');
  assert.deepEqual(replies.map(event => 'answerModel' in event ? event.answerModel : undefined),
    [undefined, 'qwen/qwen3.5-9b', 'z-ai/glm-5.3-flash', undefined, 'z-ai/glm-5.3-flash', undefined]);
  const results = s.journal.snapshot().events.filter(event => event.event === 'answer.model_query');
  assert.deepEqual(results.map(event => event.detail.answerTurnId), [undefined, talkerTurn, glmTurn]);
});

test('text attribution uses the previous delivered reply and preserves ordinary dialogue', async t => {
  const s = await session(t, async () => local, 'openrouter', {sessionMode: 'text'});
  await s.call.text('Кто сейчас говорил на встрече?');
  const glmTurn = s.call.diagnosticContext.turnId;
  await s.call.text('А какая модель сейчас ответила, GLM или Qwen?');
  assert.match(s.transcripts().at(-1)!, /GLM/);
  assert.deepEqual(s.counts(), [0, 1]);
  assert.deepEqual(s.journal.snapshot().answerEvents.filter(event => event.event.startsWith('answer.')).map(event => event.detail), [
    {turnId: glmTurn, answerModel: 'z-ai/glm-5.3-flash'},
    {turnId: glmTurn, answerModel: 'z-ai/glm-5.3-flash', mode: 'text'},
    {turnId: s.call.diagnosticContext.turnId, answerTurnId: glmTurn, answerModel: 'z-ai/glm-5.3-flash', status: 'confirmed'},
  ]);
});

test('eligible reply uses the local model and normal audio output only once', async t => {
  const s = await session(t, async () => local);
  await s.call.text('Привет!');
  assert.deepEqual(s.counts(), [1, 0]);
  assert.deepEqual(s.audio(), [local]);
});

test('cloud Talker knows its intermediary role and a successful reply is spoken once', async t => {
  let reasonerSignal: AbortSignal | undefined;
  const s = await session(t, async messages => {
    assert.match(messages[0].content, /fast Talker/);
    assert.match(messages[0].content, /DEFER_WAIT/);
    assert.match(messages[0].content, /Register:/);
    return local;
  }, 'openrouter', { beforeReasonerText: async signal => { reasonerSignal=signal; await setImmediate(); } });
  for (const turn of ['Спрашиваю, как дела у тебя?', 'Нет, потому что я спрашиваю, как у тебя дела?', 'Привет, как твои дела?']) {
    await s.call.text(turn);
    assert.ok(reasonerSignal?.aborted);
  }
  assert.deepEqual(s.counts(), [3, 3]);
  assert.deepEqual(s.audio(), [local, local, local]);
  assert.equal(s.events.filter(event => event.type === 'error').length, 0);
});

test('a report about how the user is doing goes to GLM when it refers back to the exchange', async t => {
  const opening = 'Всё хорошо, спасибо, у тебя как проходит день?';
  const reasonerInputs: Array<{role: string; content: string}[]> = [];
  const s = await session(t, async () => opening, 'openrouter', {
    beforeReasonerText: () => setImmediate(),
    onReasonerRequest: messages => reasonerInputs.push(messages),
  });
  await s.call.text('Привет, как дела?');
  const openingTurn = s.call.diagnosticContext.turnId;
  assert.equal(s.audio().at(-1), opening);
  s.call.played(openingTurn, 0);
  s.call.playbackDone(openingTurn);

  for (const text of ['У меня тоже всё нормально.', 'Ну да, у меня тоже всё хорошо!', "I'm fine too."]) {
    await s.call.text(text);
    assert.equal(s.audio().at(-1), cloud);
    assert.equal(s.journal.snapshot().answerEvents.at(-1)?.detail.answerModel, 'z-ai/glm-5.3-flash');
  }
  assert.deepEqual(s.counts(), [1, 4]);
  assert.ok(reasonerInputs[1].some(message => message.role === 'assistant' && message.content === opening));
});

test('GLM starts before Talker answers and can speak without waiting out its budget', async t => {
  let talkerSignal: AbortSignal | undefined;
  let releaseTalker!: (text: string) => void;
  let releaseReasoner!: () => void;
  const s = await session(t, async (_messages, signal) => {
    talkerSignal = signal;
    return new Promise(resolve => { releaseTalker = resolve; });
  }, 'openrouter', { beforeReasonerText: () => new Promise(resolve => { releaseReasoner = resolve; }) });
  const reply = s.call.text('Thanks a lot.');
  await setImmediate();
  assert.deepEqual(s.counts(), [1, 1]);
  releaseReasoner();
  await reply;
  assert.ok(talkerSignal?.aborted);
  releaseTalker('You are welcome!');
  assert.deepEqual(s.audio(), [cloud]);
  const routing = s.journal.snapshot().answerEvents.filter(event => event.detail.turnId === s.call.diagnosticContext.turnId);
  assert.deepEqual(routing.map(event => event.event),
    ['talker.route', 'talker.start', 'llm.request', 'talker.race', 'answer.model']);
  assert.equal(routing.find(event => event.event === 'talker.race')?.detail.status, 'reasoner');
});

test('a cloud GLM failure before the first group still allows a valid Talker reply', async t => {
  const s = await session(t, async () => { await setImmediate(); return local; }, 'openrouter', {
    beforeReasonerText: async () => { throw new Error('test outage'); },
  });
  await s.call.text('Привет!');
  assert.deepEqual(s.counts(), [1, 1]);
  assert.deepEqual(s.audio(), [local]);
  assert.equal(s.events.filter(event => event.type === 'error').length, 0);
});

test('cloud Qwen uses the pinned streaming route and never reads a partial answer aloud', async t => {
  const signal = new AbortController().signal;
  const request = t.mock.method(globalThis, 'fetch', async (url: string, init?: RequestInit) => {
    assert.equal(url, 'https://openrouter.ai/api/v1/chat/completions');
    assert.equal(init?.signal, signal);
    const body = JSON.parse(String(init?.body));
    assert.equal(body.model, 'qwen/qwen3.5-9b');
    assert.deepEqual(body.provider.only, ['primeintellect/fast']);
    assert.deepEqual(body.reasoning, { enabled: false });
    assert.equal(body.stream, true);
    assert.equal(body.max_tokens, 48);
    const chunk = { choices: [{ delta: { content: 'Привет!' }, finish_reason: 'length' }] };
    return new Response('data: ' + JSON.stringify(chunk) + '\n\ndata: [DONE]\n\n', {
      headers: { 'Content-Type': 'text/event-stream' },
    });
  });
  const { OPENROUTER_TALKER_MODEL: model } = readConfig({ OPENROUTER_TALKER_MODEL: 'qwen/qwen3.5-9b' });
  const reply = createOpenRouterTalker('test', model!);
  await assert.rejects(reply([{ role: 'user', content: 'Привет!' }], signal), /incomplete_response/);
  assert.equal(request.mock.callCount(), 1);
});

test('no implicit cloud Talker, and Liora ignores even explicit fast routes',()=>{
  const base={LLM_PROVIDER:'openrouter',OPENROUTER_LLM_MODEL:'z-ai/glm-5.3-flash',VOICE_TALKER_MODE:'openrouter'};
  assert.equal(talkerEnabled(readConfig(base)),false);
  assert.throws(()=>readConfig({...base,OPENROUTER_TALKER_MODEL:'mistralai/ministral-3b-2512'}));
  for(const mode of ['pilot','openrouter']){
    assert.equal(talkerEnabled(readConfig({...base,VOICE_TALKER_MODE:mode,OPENROUTER_TALKER_MODEL:'qwen/qwen3.5-9b',
      TTS_PROVIDER:'grok',GROK_TTS_VOICE:'liora'})),false);
  }
});

const waiting = 'Дай секунду подумать.';
const pack: NonNullable<CallDependencies['reactionPack']> = [{
  id: 'think', text: waiting, when: 'Сложный вопрос', language: 'ru', purpose: 'waiting', waitingFallback: true,
  audio: { pcm: 'AQA=', sampleRate: 24000, text: waiting, segmentId: -1 },
}];

test('cloud handoff starts GLM immediately and can admit one recorded waiting clip', async t => {
  let release!: () => void;
  const waitingForGlm = new Promise<void>(resolve => { release = resolve; });
  const s = await session(t, async () => 'DEFER_WAIT', 'openrouter', {
    reactionPack: pack, beforeReasonerText: () => waitingForGlm,
  });
  const reply = s.call.text('А почему?');
  await setImmediate();
  assert.deepEqual(s.counts(), [1, 1]);
  assert.deepEqual(s.reactions(), []);
  await setTimeout(1250);
  assert.deepEqual(s.reactions(), [waiting]);
  release();
  await reply;
  assert.deepEqual(s.audio(), [cloud]);
  assert.ok(!s.transcripts().includes('DEFER_WAIT'));
});

test('cloud delegates without filler, and ready main audio and Jev win over a pending handoff clip', async t => {
  const plain = await session(t, async () => 'DEFER', 'openrouter', { reactionPack: pack });
  const fast = await session(t, async () => 'DEFER_WAIT', 'openrouter', { reactionPack: pack });
  let release!: () => void;
  const waitingForGlm = new Promise<void>(resolve => { release = resolve; });
  const jev = await session(t, async () => 'DEFER_WAIT', 'openrouter', {
    reactionPack: pack, beforeReasonerText: () => waitingForGlm,
    decision: async () => ({ type: 'choice', choice: 'think', confidence: 1, suitability: 1, cost: undefined }),
  });
  const reply = jev.call.text('А почему?');
  await Promise.all([plain.call.text('А почему?'), fast.call.text('А почему?')]);
  await setTimeout(1250);
  assert.deepEqual(plain.reactions(), []);
  assert.deepEqual(fast.reactions(), []);
  assert.deepEqual(jev.reactions(), [waiting]);
  release();
  await reply;
  for (const s of [plain, fast, jev]) {
    assert.deepEqual(s.counts(), [1, 1]);
    assert.deepEqual(s.audio(), [cloud]);
  }
});

test('cancelling a handoff clears its waiting clip and the in-flight answer', async t => {
  let release!: () => void;
  let releaseTalker!: (text: string) => void;
  let talkerSignal: AbortSignal | undefined;
  let reasonerSignal: AbortSignal | undefined;
  const waitingForGlm = new Promise<void>(resolve => { release = resolve; });
  const s = await session(t, (_messages, signal) => {
    talkerSignal = signal;
    return new Promise(resolve => { releaseTalker = resolve; });
  }, 'openrouter', {
    reactionPack: pack, beforeReasonerText: signal => { reasonerSignal = signal; return waitingForGlm; },
  });
  const reply = s.call.text('А почему?');
  await setImmediate();
  assert.deepEqual(s.counts(), [1, 1]);
  await s.call.text('Стоп, дай я поясню.');
  assert.ok(talkerSignal?.aborted);
  assert.ok(reasonerSignal?.aborted);
  releaseTalker('DEFER_WAIT');
  release();
  await reply;
  await setTimeout(1250);
  assert.deepEqual(s.counts(), [1, 1]);
  assert.deepEqual(s.reactions(), []);
  assert.deepEqual(s.audio(), []);
});

test('complex input and the ordinary profile bypass Talker', async t => {
  for (const mode of ['pilot', 'openrouter']) {
    const pilot = await session(t, async () => local, mode);
    await pilot.call.text('Привет, объясни, почему идёт снег.');
    await pilot.call.text('У меня тоже нормально. Что ты за модель?');
    assert.deepEqual(pilot.counts(), [0, 2]);
    assert.deepEqual(pilot.audio(), [cloud, cloud]);
  }

  const ordinary = await session(t, async () => local, 'off');
  await ordinary.call.text('Привет!');
  assert.deepEqual(ordinary.counts(), [0, 1]);
});

test('local decline, network error and timeout each fall back to GLM once', async t => {
  for (const reason of ['defer', 'error', 'timeout', 'wrong_language', 'markup']) {
    const s = await session(t, async () => {
      if (reason === 'defer') return 'DEFER';
      if (reason === 'wrong_language') return 'Thanks a lot!';
      if (reason === 'markup') return '<laugh>Спасибо!';
      if (reason === 'error') throw Error('unavailable');
      return new Promise(() => {});
    });
    await s.call.text('Спасибо.');
    assert.deepEqual(s.counts(), [1, 1], reason);
    assert.deepEqual(s.audio(), [cloud], reason);
  }
});

test('yield cancels the local request with neither a late answer nor a GLM fallback', async t => {
  let signal: AbortSignal | undefined;
  let resolve!: (value: string) => void;
  const s = await session(t, async (_messages, current) => {
    signal = current;
    return new Promise(finish => { resolve = finish; });
  });
  const reply = s.call.text('Привет!');
  await s.call.text('Стоп, дай я поясню.');
  assert.ok(signal?.aborted);
  resolve(local);
  await reply;
  assert.deepEqual(s.counts(), [1, 0]);
  assert.deepEqual(s.audio(), []);
});

test('Talker sends a bounded non-thinking request and discards a truncated reply', async () => {
  const signal = new AbortController().signal;
  const reply = createTalker('http://127.0.0.1:11434', async (url, init) => {
    assert.equal(String(url), 'http://127.0.0.1:11434/api/chat');
    assert.equal(init?.signal, signal);
    const body = JSON.parse(String(init?.body));
    assert.equal(body.model, 'qwen3:1.7b');
    assert.equal(body.think, false);
    assert.equal(body.stream, false);
    assert.equal(body.options.num_predict, 40);
    return Response.json({ done: true, done_reason: 'length', message: { content: 'Доброе утро' } });
  });
  assert.equal(await reply([{ role: 'user', content: 'Доброе утро!' }], signal), undefined);
});

test('three active local calls share the pilot budget and a fourth starts GLM immediately', async t => {
  let release!: (value: string) => void;
  const localJob = new Promise<string>(resolve => { release = resolve; });
  const calls = await Promise.all(Array.from({ length: 4 }, () => session(t, () => localJob)));
  const replies = calls.map(({call}) => call.text('Привет!'));
  await replies[3];
  assert.deepEqual(calls.map(s => s.counts()), [[1, 0], [1, 0], [1, 0], [0, 1]]);
  release(local);
  await Promise.all(replies);
});

test('Tatiana social pilot opens only standalone status replies in the cloud race',()=>{
  const text='Да, вообще норм.';
  assert.equal(talkerEligible(text,[],true),false);
  assert.equal(talkerEligible(text,[],false,true),false);
  for(const simple of [text,'Ну да, всё норм!','У меня всё норм.','Yeah, all good.','I am doing fine, thanks.'])
    assert.equal(talkerEligible(simple,[],true,true),true,simple);
  for(const complex of ['Да, вообще норм?','Да, вообще не норм.','У меня тоже всё нормально.',"I'm fine too.",
    'Норм, а как исправить API?','Yeah, all good. Why is it slow?','Да, вообще норм, но объясни.','Ага.'])
    assert.equal(talkerEligible(complex,[],true,true),false,complex);
  assert.equal(talkerEligible(text,[{role:'system',content:'Test'},{role:'user',content:'Это опасность.'}],true,true),false);
});

for(const defer of [false,true])test('Tatiana social race submits GLM immediately, DEFER='+defer,async t=>{
  const answer='Рада слышать!';
  const s=await session(t,async()=>defer?'DEFER':answer,'openrouter',{tatiana:true,beforeReasonerText:()=>setImmediate()});
  await s.call.text('Да, вообще норм.');
  assert.deepEqual(s.counts(),[1,1]);
  assert.deepEqual(s.audio(),[defer?cloud:answer]);
  assert.equal(s.journal.snapshot().answerEvents.at(-1)?.detail.answerModel,defer?'z-ai/glm-5.3-flash':'qwen/qwen3.5-9b');
});

test('topic closure needs a heard prior turn and does not swallow a new request',()=>{
  const prior='Можем сменить тему.';
  const history=[{role:'system',content:'x'},{role:'assistant',content:prior}];
  const scope=(text:string,heard=prior)=>talkerScope(text,history,true,true,true,heard);
  for(const text of ['Ну ладно, хорошо, не буду.','Okay, got it.', 'Ладно, ладно.']){
    assert.equal(scope(text),'acknowledgement');
    assert.equal(scope(text,''),'missing_context');
    assert.equal(scope(text,'Не тот ответ.'),'missing_context');
  }
  for(const text of ['Ладно, расскажи про пинг-понг.','Ну ладно?','Привет, да, не о чем хорошем.','Okay, send it.'])
    assert.equal(scope(text),'outside_talker_scope',text);
});

test('expanded social pilot accepts standalone RU/EN check-ins, never a partial match',()=>{
  for(const text of ['Привет как твои дела?','Слушай, как настроение?','Ты тут?','Добрый день! Вы меня слышите?',
    'Ну приветик, как прошёл твой день?', 'Hey can you hear me?', 'How’s your day going?']){
    assert.equal(talkerScope(text,[],true,true,true),'check_in',text);
    assert.equal(talkerScope(text,[],true,true,false),'outside_talker_scope',text);
    assert.equal(talkerScope(text,[],true,false,true),'outside_talker_scope',text);
  }
  for(const text of ['А у меня тоже всё хорошо.','Привет, как твои дела и что по проекту?', 'Как дела с заказом?',
    'Как настроение после того разговора?', 'Hey can you hear me and explain this?', 'Как мне поступить?', 'Как твои дела? Стой.'])
    assert.equal(talkerScope(text,[],true,true,true),'outside_talker_scope',text);
  assert.equal(talkerScope('Ты тут?',[{role:'system',content:'x'},{role:'user',content:'Это опасность.'}],true,true,true),'serious_context');
  assert.equal(talkerScope('Привет '.repeat(400),[],true,true,true),'long_input');
});


test('a personalized turn never promotes an uninformed fast reply, and Jev receives only its register',async t=>{
  let prompt='',decisionAddress='',prior='';
  const f=await session(t,async()=> 'Неверный ответ.','openrouter',{
    readTurn:async()=>({address:'formal',price:{code:'TEST',rub:59}}),
    onReasonerRequest:messages=>{prompt=messages[0].content;},
    decision:async(_key,context)=>{
      decisionAddress=context.address??'';prior=context.previousAssistant;
      assert.ok(!JSON.stringify(context).includes('TEST'));
      return {type:'choice',choice:'quiet',confidence:1,suitability:1,cost:undefined};
    },
    reactionPack:[{id:'one',register:'neutral',text:'Понятно.',when:'Рассказ',audio:{text:'Понятно.',pcm:'AQA=',sampleRate:24000,segmentId:-1}}],
  });
  await f.call.text('Как дела?');
  assert.deepEqual(f.counts(),[0,1]);
  assert.match(prompt,/«вы»/);assert.equal(decisionAddress,'formal');assert.equal(prior,'');
});

test('Talker personal check-ins require the full turn and leave contextual continuations to GLM',()=>{
  for(const text of ['Привет, что у тебя нового?', 'Как у вас день проходит?', 'How have you been?', 'Чем занимаешься?']){
    assert.equal(talkerScope(text,[],true,true,true),'check_in',text);
    assert.equal(talkerScope(text,[],true,true,false),'outside_talker_scope',text);
  }
  for(const text of ['Что у тебя нового по заказу?', 'Как у тебя день проходит, помнишь меня?', 'How have you been doing on this project?'])
    assert.equal(talkerScope(text,[],true,true,true),'outside_talker_scope',text);
});

test('casual check-ins can race with verified preferences, never bare agreement or extra tasks',()=>{
  for(const text of ['Ну привет, как ты там сегодня?', 'Как у вас сегодня настроение?', 'Как твой день?',
    'Привет, как оно?', 'Hey, how’s everything going?', "What's up?"]){
    assert.equal(talkerScope(text,[],true,true,true),'check_in',text);
    assert.equal(talkerScope(text,[],true,true,false),'outside_talker_scope',text);
  }
  for(const text of ['Да.', 'Да, есть такое.', 'Как твой день и что с заказом?', "What's up with my bill?"])
    assert.equal(talkerScope(text,[],true,true,true),'outside_talker_scope',text);
});
