import test from 'node:test';
import assert from 'node:assert/strict';
import { decideReaction } from '../src/providers/jev.ts';

const context={utterance:'Текст',previousAssistant:'Что ещё?',output:'speaking'};
test('Jev sends bounded dialogue to Decisions and reads typed confidence and cost',async()=>{
  const signal=new AbortController().signal;
  const r=await decideReaction('test',{...context,utterance:'а'.repeat(800),previousAssistant:'я'.repeat(300)},signal,async(url,init)=>{
    assert.equal(url,'https://openrouter.ai/api/alpha/decisions');
    assert.equal(init?.signal,signal);
    const body=JSON.parse(String(init?.body));
    assert.deepEqual(JSON.parse(body.state),{utterance:'а'.repeat(600),previousAssistant:'я'.repeat(240),outputWhenUserSpoke:'speaking'});
    assert.equal(body.model,'typesafe/jev-1.14');
    return Response.json({answers:{reaction:{type:'choice',choice:'quiet',confidence:.96}},usage:{cost:.00002}});
  });
  assert.equal(r.choice,'quiet');assert.equal(r.confidence,.96);assert.equal(r.cost,.00002);
});
test('an invalid decision or refused API request fails closed at the provider boundary',async()=>{
  const signal=new AbortController().signal;
  for(const response of [
    Response.json({answers:{reaction:{type:'choice',choice:'invented',confidence:1}}}),
    Response.json({answers:{reaction:{type:'choice',choice:'generic',confidence:2}}}),
    new Response('private provider details',{status:429}),
  ]){
    await assert.rejects(decideReaction('test',context,signal,async()=>response),err=>
      err instanceof Error&&!err.message.includes('private provider details'));
  }
});
