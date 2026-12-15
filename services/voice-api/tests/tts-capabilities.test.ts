import test from 'node:test';
import assert from 'node:assert/strict';
import { getVoiceCapabilities, resolveDelivery, plainSpeechText, renderNativeRecipe, normalizeSpeechError } from '../src/voice-capabilities.ts';
import { createVoiceBehavior } from '../src/voice-behavior.ts';
import { readConfig } from '../src/config.ts';
import { ttsProvider } from '../src/providers/tts.ts';
import { qwenSessionConfig } from '../src/providers/qwen.ts';

const identity={provider:'grok',model:'grok-voice-tts',voice:'carina',language:'auto'};
test('tone and offline effect recipes are explicit; unknown identity is ordinary without deleting independent clips', () => {
  const known=getVoiceCapabilities(identity);
  assert.equal(known.toneRecipes.warm?.id,'grok.soft');
  assert.equal(known.toneRecipes.amused,undefined);
  assert.equal(known.offlineEffectRecipes.short_laugh?.id,'grok.chuckle');
  assert.equal(resolveDelivery(known,'amused').applied,'ordinary');
  assert.equal(resolveDelivery(known,'amused').reason,'unsupported');
  for(const other of [{voice:'future'},{model:'future'},{language:'xx'}]) {
    const unknown=getVoiceCapabilities({...identity,...other});
    assert.deepEqual(unknown.toneRecipes,{});assert.deepEqual(unknown.offlineEffectRecipes,{});
    assert.ok(!('clips' in unknown),'native synthesis support does not own clip readiness');
  }
});

test('requested, policy allowed and actually mapped delivery remain distinct', () => {
  const behavior=createVoiceBehavior({instructions:'Formal.',voice:identity,behavior:{version:1,register:'formal',allowedTones:['neutral']}});
  const allowed=resolveDelivery(getVoiceCapabilities(identity),'warm',behavior);
  assert.deepEqual(allowed,{requested:'warm',allowed:'neutral',applied:'ordinary',reason:'policy'});
  const warm=resolveDelivery(getVoiceCapabilities(identity),'warm');
  assert.equal(warm.applied,'grok.soft');assert.equal(warm.recipeVersion,1);
  const unavailable=resolveDelivery(getVoiceCapabilities({...identity,voice:'future'}),'warm');
  assert.equal(unavailable.allowed,'warm');assert.equal(unavailable.applied,'ordinary');
});

test('Tatiana keeps neutral plain and only its exact identity gets native tones', () => {
  const tatiana={provider:'mistral',model:'voxtral-mini-tts-3-0',voice:'voice_3132',language:'auto'};
  const known=getVoiceCapabilities(tatiana);
  assert.equal(resolveDelivery(known,'warm').applied,'mistral.warm');
  assert.equal(resolveDelivery(known,'empathetic').applied,'mistral.empathetic');
  assert.equal(resolveDelivery(known,'neutral').applied,'ordinary');
  assert.equal(resolveDelivery(getVoiceCapabilities({...tatiana,voice:'future'}),'curious').applied,'ordinary');
  assert.equal(known.offlineEffectRecipes.short_laugh?.id,'mistral.chuckle');
  const behavior=createVoiceBehavior({instructions:'Formal.',voice:tatiana,behavior:{version:1,register:'formal',allowedTones:['neutral']}});
  assert.equal(resolveDelivery(known,'amused',behavior).applied,'ordinary');
});

test('Tatiana maps a lively palette while role restrictions and other voices keep precedence',()=>{
  const tatiana={provider:'mistral',model:'voxtral-mini-tts-3-0',voice:'voice_3132',language:'auto'};
  const capabilities=getVoiceCapabilities(tatiana);
  for(const [tone,tag] of [['happy','happy'],['surprised','surprised'],['playful','playful'],['empathetic','warm']] as const){
    const mapped=resolveDelivery(capabilities,tone);
    assert.equal(mapped.applied,`mistral.${tone}`);
    assert.equal(renderNativeRecipe(capabilities,{id:mapped.applied,version:mapped.recipeVersion!},'Вот новость [laugh].'),`[emotion=${tag}]Вот новость laugh.`);
    const formal=createVoiceBehavior({instructions:'Formal.',voice:tatiana,behavior:{version:1,allowedTones:['neutral']}});
    assert.deepEqual(resolveDelivery(capabilities,tone,formal),{requested:tone,allowed:'neutral',applied:'ordinary',reason:'policy'});
    assert.equal(resolveDelivery(getVoiceCapabilities(identity),tone).applied,tone==='empathetic'?'grok.soft':'ordinary');
  }
  assert.equal(capabilities.offlineEffectRecipes.thinking?.id,'mistral.um');
  assert.ok(!('clips' in capabilities),'native support does not approve recordings');
  const legacy=createVoiceBehavior({instructions:'An existing persona.',voice:tatiana});
  for(const tone of ['happy','surprised','playful'] as const){
    assert.deepEqual(resolveDelivery(capabilities,tone,legacy),{requested:tone,allowed:'neutral',applied:'ordinary',reason:'policy'},
      'new tones need explicit permission even when an older manifest has no voiceBehavior');
  }
});

test('ordinary text cannot execute known native controls; arbitrary meaningful brackets survive', () => {
  const text='Цитата [chuckle] и <soft>привет</soft>, [API v2], 2 < 3.';
  const plain=plainSpeechText('grok',text);
  assert.ok(!plain.includes('[chuckle]'));assert.ok(!plain.includes('<soft>'));
  assert.ok(plain.includes('chuckle'));assert.ok(plain.includes('привет'));assert.ok(plain.includes('[API v2]'));assert.ok(plain.includes('2 < 3'));
  assert.equal(renderNativeRecipe(getVoiceCapabilities(identity),{id:'grok.chuckle',version:1},''),'[chuckle]');
  assert.throws(()=>renderNativeRecipe(getVoiceCapabilities(identity),{id:'grok.chuckle',version:99},''),/unsupported/);
  assert.throws(()=>renderNativeRecipe(getVoiceCapabilities({...identity,voice:'future'}),{id:'grok.chuckle',version:1},''),/unsupported/);
});

test('Carina reports the applied recipe on first PCM, preserves original text and awaits the consumer', async t => {
  const inputs:string[]=[],received:any[]=[],deliveries:any[]=[];
  t.mock.method(globalThis,'fetch',async(_url:any,init:any)=>{
    inputs.push(JSON.parse(init.body).text);
    return new Response(new Uint8Array([1,0,2,0]),{headers:{'content-type':'audio/pcm;rate=24000;channels=1'}});
  });
  const speaker=ttsProvider(readConfig({TTS_PROVIDER:'grok',XAI_API_KEY:'test'}));
  let release!:()=>void;const blocked=new Promise<void>(r=>release=r);
  const speech=await speaker.openSpeech({...speaker,tone:'warm',signal:new AbortController().signal,
    onDelivery:(segmentId,delivery)=>deliveries.push({segmentId,delivery}),
    onAudio:async chunk=>{received.push(chunk);await blocked;},onSegmentEnd(){}});
  speech.append('Цитата [chuckle].');
  const done=speech.finish();let finished=false;void done.then(()=>finished=true);
  await new Promise(r=>setImmediate(r));
  assert.equal(received[0].sampleRate,24000);assert.equal(received[0].text,'Цитата [chuckle].');
  assert.equal(finished,false);assert.equal(inputs[0],'<soft>Цитата chuckle.</soft>');
  assert.equal(deliveries[0].delivery.applied,'grok.soft');
  release();await done;speech.close();
});

test('offline recipe uses a separate validated path instead of executing markup through append', async t => {
  const inputs:string[]=[];
  t.mock.method(globalThis,'fetch',async(_url:any,init:any)=>{inputs.push(JSON.parse(init.body).text);return new Response(new Uint8Array([1,0]),{headers:{'content-type':'audio/pcm'}});});
  const speaker=ttsProvider(readConfig({TTS_PROVIDER:'grok',XAI_API_KEY:'test'}));
  await speaker.renderRecipe({id:'grok.chuckle',version:1},{...speaker,signal:new AbortController().signal,onAudio(){},onSegmentEnd(){}});
  assert.deepEqual(inputs,['[chuckle]']);
});

test('Qwen no longer assigns a bus station profession or Russian to all deployments', () => {
  const neutral=qwenSessionConfig('Serena','qwen3-tts-instruct-flash-realtime');
  assert.equal(neutral.language_type,'Auto');assert.ok(!JSON.stringify(neutral).includes('bus station'));
  const configured=qwenSessionConfig('Serena','qwen3-tts-instruct-flash-realtime',{instruction:'Speak calmly and formally.',language:'en'});
  assert.equal(configured.language_type,'English');assert.equal(configured.instructions,'Speak calmly and formally.');
});

test('provider failures have bounded common categories without exposing credentials', () => {
  for(const [message,expected] of [['HTTP 429','rate_limit'],['HTTP 402','funding'],['Timeout','timeout'],['invalid PCM','invalid_audio'],['unsupported recipe','unsupported'],['connection closed','unavailable']]) {
    assert.equal(normalizeSpeechError(new Error(message)),expected);
  }
  assert.equal(normalizeSpeechError(new DOMException('Aborted','AbortError')),'canceled');
});


test('Tatiana disfluencies use the offline route while dialogue cannot execute native tags',()=>{
 const known=getVoiceCapabilities({provider:'mistral',model:'voxtral-mini-tts-3-0',voice:'voice_3132',language:'auto'});
 for(const [intent,rendered] of [['thinking','[um]'],['short_laugh','[chuckle]'],['sigh','[sigh]'],['hum','[emotion=warm]Угу.']] as const){
  const recipe=known.offlineEffectRecipes[intent];assert.ok(recipe);
  assert.equal(renderNativeRecipe(known,recipe,'Угу.'),rendered);
 }
 assert.equal(plainSpeechText('mistral','[um] [pace=fast]Суть.'),'um pace=fastСуть.');
});

test('Liora uses Grok recipes and the same spoken interruption gate without Voxtral controls',()=>{
  const voice=getVoiceCapabilities({...identity,voice:'liora'});
  assert.equal(voice.spokenInterruption,true);
  assert.equal(voice.realtimeReply,undefined);
  assert.equal(getVoiceCapabilities(identity).spokenInterruption,undefined);
  assert.equal(renderNativeRecipe(voice,voice.offlineEffectRecipes.laugh!,'(смех)'),'[laugh]');
  assert.equal(renderNativeRecipe(voice,voice.offlineEffectRecipes.short_laugh!,''),'[chuckle]');
  assert.equal(renderNativeRecipe(voice,voice.toneRecipes.happy!,'Супер!'),'<emphasis>Супер!</emphasis>');
  assert.equal(resolveDelivery(voice,'playful',undefined,true).applied,'grok.soft');
  assert.equal(resolveDelivery(voice,'curious').applied,'ordinary');
  assert.equal(plainSpeechText('grok','<emphasis>Hi</emphasis> [laugh]'),'emphasisHiemphasis laugh');
});
