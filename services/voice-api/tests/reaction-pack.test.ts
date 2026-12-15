import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, writeFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { readConfig } from '../src/config.ts';
import { readClip, encodeClip, readPack, clipPath, clipRecipe, ReactionHistory } from '../src/reaction-pack.ts';
import { decideReaction } from '../src/providers/jev.ts';

const clips = ['steps','compare','think'].map(id => ({
  id, when:id, text:id, audio:{sampleRate:24000, pcm:'AQA=', segmentId:-1, text:id},
}));
test('recently heard clips, a rolling rate limit, and counts belong to one session', () => {
  const history = new ReactionHistory();
  history.advance(); history.heard('steps'); history.heard('steps');
  history.advance(); assert.deepEqual(history.candidates(clips).map(p=>p.id), ['compare','think']);
  history.heard('compare');
  history.advance(); assert.deepEqual(history.candidates(clips), []);
  history.advance(); assert.deepEqual(history.candidates(clips), []);
  history.advance(); assert.deepEqual(history.candidates(clips).map(p=>p.id), ['think']);
  history.advance(); history.advance();
  assert.deepEqual(history.candidates(clips).map(p=>[p.id,p.heard]), [['think',0],['steps',1]]);
  assert.equal(new ReactionHistory().candidates(clips).length,3);
});

test('recordings depend on voice, delivery and text, and corrupt files can be regenerated',async t=>{
  const dir = await mkdtemp(join(tmpdir(),'voice-pack-'));
  t.after(()=>rm(dir,{recursive:true,force:true}));
  const config = readConfig({VOICE_CLIP_DIR:dir,TTS_PROVIDER:'openrouter',OPENROUTER_TTS_MODEL:'google/gemini-3.8-flash-lite-tts',OPENROUTER_TTS_VOICE:'Sulafat'});
  const text='Давай сравним.';
  const path=clipPath(config,text);
  const plain={id:'compare',text,when:'compare'};
  assert.equal(clipRecipe(config,plain)?.path,path);
  const expressive={...plain,vocalTag:'chuckle' as const,delivery:'One quiet chuckle.'};
  const recipe=clipRecipe(config,expressive);
  assert.equal(recipe?.input,'<chuckle>');
  assert.ok(recipe?.instruction?.includes(expressive.delivery));
  assert.notEqual(recipe?.path,clipRecipe(config,{...expressive,delivery:'Louder.'})?.path);
  assert.equal(clipRecipe({...config,TTS_PROVIDER:'yandex'},expressive),undefined);
  assert.notEqual(clipPath({...config,OPENROUTER_TTS_VOICE:'Achernar'},text), path);
  assert.notEqual(clipPath({...config,OPENROUTER_TTS_INSTRUCTION:'Быстрее.'},text), path);
  assert.notEqual(clipPath(config,'Давай по порядку.'), path);
  assert.equal(clipPath({...config,ASSISTANT_GREETING:'Здравствуйте!'},text), path);
  assert.equal(readClip(path,text), undefined);
  const bytes=Buffer.alloc(12000,1), wav=encodeClip(bytes,24000);
  await writeFile(path,wav); assert.equal(readClip(path,text)?.pcm,bytes.toString('base64'));
  await writeFile(path,wav.subarray(0,-2)); assert.equal(readClip(path,text),undefined);
  await writeFile(path, JSON.stringify({phrases:[{id:'one',text,when:'Сравнение'},{id:'two',text,when:'Ещё сравнение'}]}));
  assert.throws(()=>readPack(path));
});

test('pack decisions include play counts and reject choices outside recorded candidates',async()=>{
  const context = {utterance:'Сравни',previousAssistant:'',output:'listening',candidates:[{id:'compare',text:'Сравним.',when:'comparison',heard:2}]};
  const signal = AbortSignal.timeout(1000);
  for (const id of ['compare','unrecorded']) {
    const decision=decideReaction('test',context,signal,async (_url, init)=>{
      const body=JSON.parse(String(init?.body));
      assert.deepEqual(JSON.parse(body.state).playsThisCall,{compare:2});
      assert.deepEqual(Object.keys(body.questions.reaction.criteria),['quiet','compare']);
      return Response.json({answers:{reaction:{type:'choice',choice:id,confidence:.57},suitable:{type:'noul',noul:.94}}});
    });
    if (id==='compare') assert.equal((await decision).suitability,.94);
    else await assert.rejects(decision);
  }
});
