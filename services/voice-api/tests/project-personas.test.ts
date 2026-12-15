import test from 'node:test';
import assert from 'node:assert/strict';
import { once } from 'node:events';
import { mkdtemp, writeFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { WebSocket } from 'ws';
import { createVoiceServer } from '../src/index.ts';
import { readConfig } from '../src/config.ts';
import {selectReactionCandidates} from '../src/providers/jev.ts';
import { loadProject } from '../src/project.ts';
import { describePhrase, recordedPhrases } from '../src/reaction-pack.ts';
import { personaCatalogSchema, type ServerEvent } from '@voice/voice-protocol';

const demoPath = new URL('../../../projects/voice-demo/project.json', import.meta.url).pathname;
const demoConfig = () => readConfig({ VOICE_PROJECT_CONFIG: decodeURIComponent(demoPath), OPENROUTER_API_KEY: 'test-secret', XAI_API_KEY: 'test-xai-secret', MISTRAL_API_KEY: 'test-mistral-secret',
  WAITING_PHRASES_MODE: 'off', STT_PROVIDER: 'vosk' });

test('two deployments isolate defaults, voices and private settings', () => {
  const base = loadProject(readConfig({ ASSISTANT_GREETING: 'Добрый день!' }));
  const demo = loadProject(demoConfig());
  assert.equal(base.defaultConfig.ASSISTANT_GREETING, 'Добрый день!');
  assert.equal(base.configs.has('escort'), false);
  assert.equal(demo.defaultConfig.TTS_PROVIDER, 'grok');
  assert.equal(demo.defaultConfig.GROK_TTS_VOICE, 'carina');
  assert.equal(demo.configs.get('tatiana')?.TTS_PROVIDER,'mistral');
  assert.equal(demo.configs.get('tatiana')?.VOICE_EXPRESSION_MODE,'pilot');
  assert.equal(demo.defaultConfig.VOICE_EXPRESSION_MODE,'legacy');
  assert.deepEqual(demo.configs.get('tatiana')?.VOICE_BEHAVIOR?.policy.allowedPaces,['normal','slow']);
  assert.notEqual(demo.configs.get('tatiana')?.ASSISTANT_INSTRUCTIONS,demo.defaultConfig.ASSISTANT_INSTRUCTIONS);
  assert.ok(demo.configs.get('tatiana')?.ASSISTANT_INSTRUCTIONS.includes('вовлечённая'));
  assert.ok(demo.configs.get('tatiana')?.VOICE_BEHAVIOR?.policy.allowedTones.includes('happy'));
  assert.ok(!demo.defaultConfig.VOICE_BEHAVIOR?.policy.allowedTones.includes('happy'));
  assert.equal(demo.configs.get('sulafat')?.OPENROUTER_TTS_VOICE,'Sulafat');
  assert.equal(demo.configs.get('assistant')?.OPENROUTER_TTS_VOICE, 'Achernar');
  assert.notEqual(base.catalog.projectId, demo.catalog.projectId);
  assert.ok(demo.defaultConfig.ASSISTANT_INSTRUCTIONS.includes('спокойная'));
  assert.equal(demo.packs.get('companion')?.length, 19);
  assert.ok(!JSON.stringify(demo.catalog).includes('test-secret'));
  assert.ok(!JSON.stringify(demo.catalog).includes('test-xai-secret'));
  assert.ok(!JSON.stringify(demo.catalog).includes('test-mistral-secret'));
});

test('Liora uses the bilingual audition settings and cannot borrow another voice’s Jev clips', () => {
  const demo = loadProject(demoConfig());
  const profile = demo.configs.get('liora');
  assert.ok(profile);
  assert.equal(profile.TTS_PROVIDER, 'grok');
  assert.equal(profile.GROK_TTS_VOICE, 'liora');
  assert.equal(profile.GROK_TTS_LANGUAGE, 'auto');
  assert.equal(profile.GROK_TTS_SPEED, 1.05);
  assert.equal(profile.GROK_TTS_LATENCY, 1);
  assert.equal(profile.VOICE_EXPRESSION_MODE, 'pilot');
  const pack = demo.packs.get('liora');
  assert.ok(pack);
  assert.equal(profile.VOICE_BEHAVIOR?.policy.reactionMode, 'responsive');
  assert.equal(demo.packFiles.get('tatiana'),demo.packFiles.get('liora'));
  const original=demo.packs.get('tatiana')!;
  assert.equal(pack.length,390);
  const added=pack.filter(c=>/^r\d{2}-(ru|en)$/.test(c.id));
  assert.equal(added.length,28);
  assert.ok(added.every(c=>c.recordings?.some(r=>r.voice==='liora')));
  assert.deepEqual(pack.map(p=>p.id),original.map(p=>p.id));
  assert.deepEqual(recordedPhrases(profile,original),[]);
  assert.deepEqual(recordedPhrases(demo.configs.get('tatiana')!,pack),[]);
  for (const phrase of pack) {
    assert.ok(phrase.recordings?.every(r=>r.voice==='liora'));
    assert.equal(describePhrase(profile,phrase,false,undefined,true).canGenerate,true,phrase.id);
  }
  const eligible=recordedPhrases(profile,pack);
  assert.ok(eligible.every(p=>p.recording?.voice==='liora'&&p.recording.status==='approved'));
  assert.equal(eligible.length,166);
  assert.equal(eligible.filter(c=>c.cue).length,125);
  const recent=eligible.filter(c=>/^r\d{2}-/.test(c.id));
  assert.equal(recent.length,24);
  assert.ok(recent.every(c=>c.recording?.address&&c.recording.durationMs<=1500));
  const bank=eligible.map(c=>({...c,heard:0})),offered=new Set<string>();
  const shortlist=(text:string,rotation:number,reasonerWait:'unknown'|'short'='unknown')=>
    selectReactionCandidates(bank,profile.VOICE_BEHAVIOR,text,false,{previousAssistant:'',rotation,reasonerWait});
  for(const [text,cue] of [['Что значит гибкий график?','thinking'],['What does teamwork mean?','thinking'],
    ['Нет, я говорю про расписание.','clarify'],['No, I mean the calendar.','clarify']]){
    const choices=Array.from({length:48},(_,i)=>shortlist(text,i)).flat();
    assert.ok(choices.some(c=>c.cue===cue&&recent.some(r=>r.id===c.id)),text);
  }
  const story='Сегодня я весь день гулял по городу.';
  const rotation=Array.from({length:36},(_,i)=>shortlist(story,i)[0]);
  assert.ok(rotation.some(c=>c.recording!.durationMs>800));
  assert.ok(rotation.every(c=>c.recording!.durationMs<=1400&&c.cue==='neutral'));
  assert.ok(Array.from({length:36},(_,i)=>shortlist(story,i,'short')[0]).every(c=>c.recording!.durationMs<=800));
  const unseen=bank.map(c=>({...c,heard:c.id===rotation[0].id?1:0}));
  assert.notEqual(selectReactionCandidates(unseen,profile.VOICE_BEHAVIOR,story,false,
    {previousAssistant:'',rotation:0,reasonerWait:'unknown'})[0].id,rotation[0].id);
  for(const text of [
    'Помоги мне выбрать','Объясни пожалуйста простыми словами как работает генератор.', 'Объясни',
    'Explain this','What do you think about this idea?', 'Я имел в виду время.', 'To clarify, this morning.',
    'Сравни самолёт и поезд.', 'Compare two routes.', 'Всё тормозит.', 'There is a delay.', 'Я выиграл!',
    'I did it!', 'Внезапно!','Unexpected news!', 'Я очень расстроен.', 'I meant tomorrow.',
    'Compare the two options.', 'Which is better?', 'To clarify, in the morning.', 'Вдруг я понял.',
    'Расскажи мне про кино.', 'Я уточню.', 'Как это устроено?', 'Как сравнить?', 'It was a surprise!',
    'I passed my test!', 'Great news!', 'Почему задержка?', 'Объясни пожалуйста.', 'У меня получилось!',
    'Slow again.', 'How do I start?', 'Я расстроилась.',
  ]){
    for(let rotation=1;rotation<=48;rotation++){
      const options={previousAssistant:'',rotation,reasonerWait:'unknown' as const};
      for(const c of selectReactionCandidates(bank,profile.VOICE_BEHAVIOR,text,false,options))offered.add(c.id);
    }
  }
  assert.deepEqual(recent.filter(c=>!offered.has(c.id)).map(c=>c.id),[]);
  assert.deepEqual(added.filter(c=>!recent.some(r=>r.id===c.id)).map(c=>c.id),['r02-ru','r02-en','r04-en','r14-en']);
  assert.ok(recordedPhrases(demo.configs.get('tatiana')!,original).length>0);
});

test('rejects invalid project files before accepting calls', async t => {
  const dir = await mkdtemp(join(tmpdir(), 'golos-project-'));
  t.after(() => rm(dir, { recursive: true, force: true }));
  const file = join(dir, 'project.json');
  const persona = { id: 'one', name: 'Одна' };
  const manifest = { id:'test', name:'Тест', defaultPersonaId:'one', personas:[persona] };
  const config = readConfig({ VOICE_PROJECT_CONFIG:file });
  for (const invalid of [{ personas:[persona, persona] }, { defaultPersonaId:'absent' },
    { personas:[{...persona, voiceId:'missing'}] }, { voices:{ bad:{ provider:'openrouter', model:'m', voice:'v', key:'secret' } } }]) {
    await writeFile(file, JSON.stringify({...manifest, ...invalid}));
    assert.throws(() => loadProject(config));
  }
});

test('voiceBehavior is optional, private and pinned independently of later catalogue loads', async t => {
  const dir=await mkdtemp(join(tmpdir(),'golos-behavior-'));
  t.after(()=>rm(dir,{recursive:true,force:true}));
  const file=join(dir,'project.json'),config=readConfig({VOICE_PROJECT_CONFIG:file,VOICE_EXPRESSION_MODE:'pilot'});
  const manifest={id:'test',name:'Тест',defaultPersonaId:'one',personas:[{id:'one',name:'Одна',instructions:'Спокойный характер.',
    voiceBehavior:{version:1,role:'Диспетчер',setting:'Рабочая смена',register:'formal',allowedReactions:['acknowledge']}}]};
  await writeFile(file,JSON.stringify(manifest));
  const first=loadProject(config),pinned=first.defaultConfig.VOICE_BEHAVIOR!;
  assert.equal(pinned.policy.register,'formal');
  assert.deepEqual(pinned.policy.allowedReactions,['acknowledge']);
  assert.ok(!JSON.stringify(first.catalog).includes('Диспетчер'));
  manifest.personas[0].voiceBehavior.role='Другой сотрудник';
  await writeFile(file,JSON.stringify(manifest));
  const second=loadProject(config);
  assert.notEqual(second.defaultConfig.VOICE_BEHAVIOR?.revision,pinned.revision);
  assert.equal(pinned.policy.role,'Диспетчер');
  assert.ok(Object.isFrozen(pinned));
  assert.equal(loadProject(readConfig({})).defaultConfig.VOICE_BEHAVIOR?.legacy,true);
  await writeFile(file,JSON.stringify({...manifest,personas:[{...manifest.personas[0],voiceBehavior:{version:1,minReactionGapMs:100}}]}));
  assert.throws(()=>loadProject(config));
});

test('a project explicitly maps voice variants to a stable character without merging by name or voice', async t=>{
  const dir=await mkdtemp(join(tmpdir(),'golos-characters-'));
  t.after(()=>rm(dir,{recursive:true,force:true}));
  const file=join(dir,'project.json'),config=readConfig({VOICE_PROJECT_CONFIG:file});
  const manifest={id:'pilot',name:'Пилот',defaultPersonaId:'liora',personas:[
    {id:'liora',name:'Анна',characterId:'anna'},
    {id:'tatiana',name:'Анна',characterId:'anna'},
    {id:'other',name:'Анна',characterId:'other'},
    {id:'unmapped',name:'Анна'},
  ]};
  await writeFile(file,JSON.stringify(manifest));
  const first=loadProject(config);
  assert.equal(first.characterIds.get('liora'),'anna');
  assert.equal(first.characterIds.get('tatiana'),'anna');
  assert.equal(first.characterIds.get('other'),'other');
  assert.equal(first.characterIds.has('unmapped'),false);
  assert.ok(!JSON.stringify(first.catalog).includes('characterId'));
  manifest.personas[0].characterId='new-anna';
  await writeFile(file,JSON.stringify(manifest));
  assert.equal(first.characterIds.get('liora'),'anna');
  assert.equal(loadProject(config).characterIds.get('liora'),'new-anna');
  manifest.personas[0].characterId='untrusted value';
  await writeFile(file,JSON.stringify(manifest));
  assert.throws(()=>loadProject(config));
});

test('pilot binds Liora and Tatiana to Anna but keeps each approved reaction recording with its voice',()=>{
  const file=decodeURIComponent(new URL('../../../projects/voice-integration-pilot/project.json',import.meta.url).pathname);
  const project=loadProject(readConfig({VOICE_PROJECT_CONFIG:file,XAI_API_KEY:'test-key',MISTRAL_API_KEY:'test-key'}));
  assert.equal(project.characterIds.get('liora'),'anna');
  assert.equal(project.characterIds.get('tatiana'),'anna');
  assert.equal(project.characterIds.get('companion'),'other');
  const liora=project.configs.get('liora')!,tatiana=project.configs.get('tatiana')!;
  assert.equal(liora.GROK_TTS_VOICE,'liora');
  assert.equal(tatiana.MISTRAL_TTS_VOICE,'voice_3132');
  assert.ok(recordedPhrases(liora,project.packs.get('liora')!).length>0);
  assert.ok(recordedPhrases(tatiana,project.packs.get('tatiana')!).length>0);
  assert.deepEqual(recordedPhrases(liora,project.packs.get('tatiana')!),[]);
  assert.deepEqual(recordedPhrases(tatiana,project.packs.get('liora')!),[]);
});

test('catalog, unknown IDs, concurrent voice choices and legacy starts work through the API', {timeout: 8000}, async t => {
  const heard = new Map<string,string>();
  const app = createVoiceServer({...demoConfig(), MAX_CONCURRENT_CALLS: 4}, {engine:'pipecat',ready:true,model:null,error:null}, { callDependencies: {
    voice:async () => ({ sendAudio(){}, mute(){}, close(){} }),
    speech:async options => {
      let text = '';
      return { append(line){text += line;}, async finish(){
        heard.set(text, options.voice);
        await options.onAudio({pcm:'AQA=', sampleRate:24000,segmentId:0,text});
        options.onSegmentEnd(0,text);
      },done:Promise.resolve(),close(){} };
    },
  } });
  app.server.listen(0, '127.0.0.1'); await once(app.server, 'listening');
  t.after(() => app.close());
  const address = app.server.address(); assert.ok(address && typeof address === 'object');
  const host = '127.0.0.1:' + address.port;
  const catalog = personaCatalogSchema.parse(await (await fetch('http://'+host+'/api/personas')).json());
  assert.equal(catalog.defaultPersonaId,'companion');
  assert.deepEqual(catalog.personas.map(p=>p.voice), ['carina','liora','voice_3132','Achernar','Sulafat']);
  assert.equal(catalog.personas.find(p=>p.id==='liora')?.ttsConfigured,true);
  assert.equal(catalog.personas.find(p=>p.id==='tatiana')?.ttsConfigured,true);
  const sockets: WebSocket[] = [];
  t.after(() => { for (const ws of sockets) ws.terminate(); });
  async function start(fields: {personaId?:string; greeting?:string}, expect: string) {
    const ws = new WebSocket('ws://'+host+'/ws',{origin:'http://127.0.0.1:4317'}); sockets.push(ws);
    await once(ws,'open');
    const event = new Promise<ServerEvent>(resolve => ws.on('message', raw => {
      const msg = JSON.parse(raw.toString()) as ServerEvent;
      if (msg.type === expect) resolve(msg);
    }));
    ws.send(JSON.stringify({type:'start',mode:'voice',sampleRate:24000,...fields}));
    return event;
  }
  const rejected = await start({personaId:'missing'}, 'ended');
  assert.ok(rejected.type === 'ended' && rejected.reason === 'unknown_persona');
  await Promise.all([start({personaId:'assistant',greeting:'Звонок А'},'audio_end'), start({greeting:'Звонок Б'},'audio_end'),
    start({personaId:'tatiana',greeting:'Звонок В'},'audio_end'), start({personaId:'liora',greeting:'Звонок Г'},'audio_end')]);
  assert.equal(heard.get('Звонок А'),'Achernar');
  assert.equal(heard.get('Звонок Б'),'carina');
  assert.equal(heard.get('Звонок В'),'voice_3132');
  assert.equal(heard.get('Звонок Г'),'liora');
});
