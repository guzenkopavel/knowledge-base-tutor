import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {z} from 'zod';
import * as old from '@voice/voice-protocol/course-v1';
import {speech,courseEvent,courseControl,courseOutput} from '@voice/voice-protocol/course-v2';

test('v2 control messages are versioned and cannot inject speech',()=>{
  const open={type:'course.v2.open',callId:'c',ticket:'fixture'};
  assert.ok(courseControl.safeParse(open).success);
  assert.equal(old.courseControl.safeParse(open).success,false);
  assert.equal(courseControl.safeParse({...open,type:'course.v1.open'}).success,false);
  const speak={type:'course.v2.speak',deliveryId:'d',contentRev:'h',requestId:'r'};
  assert.deepEqual(courseControl.parse(speak),speak);
  for (const patch of [{externalTts:{allowed:true}},{text:'forbidden'},{playbackId:'p'},{requestId:''},{contentRev:undefined}])
    assert.equal(courseControl.safeParse({...speak,...patch}).success,false);
  assert.equal(courseControl.safeParse({type:'course.v2.stop'}).success,false);
  const audio={type:'course.v2.audio',requestId:'r',playbackId:'p',deliveryId:'d',segment:0,
    pcm:'AAAAAA==',sampleRate:24000,spanStart:0,spanEnd:0};
  assert.deepEqual(courseOutput.parse(audio),audio);
  assert.equal(courseOutput.safeParse({...audio,requestId:undefined}).success,false);
});

test('v2 input and output sequences stay distinct and schema agrees with Python',()=>{
  const base={callId:'c',generation:2,scopeRev:'s',deliveryId:'d',seq:1};
  const input={type:'course.v2.start',...base,turnId:'t',inputRev:0};
  const issue={type:'course.v2.speak',...base,requestId:'r',playbackId:'p',contentRev:'h'};
  for (const e of [input,issue]){
    assert.deepEqual(courseEvent.parse(e),e);
    assert.equal(old.courseEvent.safeParse(e).success,false);
    assert.equal(courseEvent.safeParse({...e,seq:0}).success,false);
  }
  assert.equal(courseEvent.safeParse({...issue,turnId:'t'}).success,false);
  assert.equal(courseEvent.safeParse({...input,requestId:'r'}).success,false);
  const path=new URL('../../../packages/voice-protocol/course-v2.schema.json',import.meta.url);
  assert.deepEqual(JSON.parse(readFileSync(path,'utf8')),z.toJSONSchema(courseEvent));
});

import {CourseBoundary} from '../src/course-boundary.ts';
test('v2 accelerates only verified clear turns and preserves a continuation through 1500 ms',()=>{
  const boundary=new CourseBoundary(false,true)
  const event={type:'endpoint',v:1,callId:'c',seq:1,audioMs:1700,utteranceId:1,
    reason:'smart_turn',text:'Can I have one towel, please?'} as const
  const result=boundary.classify(event,'',null)
  assert.equal(result.end,'complete')
  assert.equal(result.waitMs,100)
  assert.equal(new CourseBoundary(false).classify(event,'',null).waitMs,420)
  for(const ms of [300,800,1500]){
    const fragment=boundary.classify({...event,text:'Can I have one…'},'',null)
    assert.equal(fragment.end,'uncertain')
    assert.ok(fragment.waitMs>ms)
  }
  for(const text of ['one sorry two towels','one or two','T']) {
    const result=boundary.classify({...event,text},'',null)
    assert.equal(result.end,'uncertain')
    assert.ok(result.waitMs>=420)
  }
  assert.equal(boundary.classify(event,'',.4).waitMs,420)
  assert.equal(boundary.classify({...event,reason:'watchdog'},'',null).waitMs,420)
})

test('external speech grants require a known version and server purpose',()=>{
  const reply={status:'accepted',contentRev:'h',text:'Hello'};
  assert.equal(speech.parse(reply).externalTts,undefined);
  const grant={allowed:false,version:1,purpose:'feedback'};
  assert.deepEqual(speech.parse({...reply,externalTts:grant}).externalTts,grant);
  for(const patch of [{purpose:'unknown'},{version:2},{allowed:1},{text:'forged'}])
    assert.equal(speech.safeParse({...reply,externalTts:{...grant,...patch}}).success,false);
});
