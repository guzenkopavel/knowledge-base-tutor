import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {z} from 'zod';
import {courseEvent,courseControl,courseOutput} from '@voice/voice-protocol/course-v1';
import {clientEventSchema} from '@voice/voice-protocol';

test('course.v1 provider and consumer fixtures stay separate from personal calls',()=>{
  const base={callId:'call',turnId:'turn',generation:1,scopeRev:'1',deliveryId:'card',seq:1,inputRev:0};
  const input={type:'course.v1.final',...base,seq:2,inputRev:1,text:'Tea',author:'verified',end:'complete'};
  assert.ok(courseEvent.safeParse({...base,type:'course.v1.start'}).success);
  assert.deepEqual(courseEvent.parse(input),input);
  for(const patch of [{seq:0},{author:'self'},{scopeRev:''},{generation:-1},{subject:'other'}])
    assert.equal(courseEvent.safeParse({...input,...patch}).success,false);
  assert.equal(courseControl.safeParse(input).success,false);
  const open={type:'course.v1.open',callId:'call',ticket:'opaque'};
  assert.ok(courseControl.safeParse(open).success);
  assert.equal(clientEventSchema.safeParse(open).success,false);
  assert.equal(courseControl.safeParse({type:'course.v1.speak',deliveryId:'card',text:'bypass'}).success,false);
  for(const status of ['review','accepted','stale','duplicate'])
    assert.ok(courseOutput.safeParse({type:'course.v1.final',turnId:'turn',inputRev:1,text:'Tea',decision:{status}}).success);
  assert.deepEqual(JSON.parse(readFileSync(new URL('../../../packages/voice-protocol/course-v1.schema.json',import.meta.url),'utf8')),z.toJSONSchema(courseEvent));
});

import {CourseBoundary} from '../src/course-boundary.ts';
test('endpoint policy distinguishes echo, speaker changes, uncertainty and wrong answers',()=>{
  const p=new CourseBoundary(true);
  const endpoint={type:'endpoint',v:1,callId:'call',seq:1,audioMs:1200,utteranceId:1,text:'Tea',reason:'smart_turn'} as const;
  const speaker={inputEpoch:0,speakers:[4],complete:true,overlap:false,spans:[],confidence:0.9};
  const check=(text:string,e= speaker,tts='')=>p.classify({...endpoint,text,speakerEvidence:e},tts,null);
  assert.equal(p.classify(endpoint,'',null).author,'unknown');
  assert.equal(check('Tea',speaker,'Do you want tea?').author,'echo');
  assert.equal(check('Tea').author,'verified');
  assert.equal(check('Tea').end,'complete');
  assert.equal(check('T').end,'uncertain');
  assert.equal(check('Tea',{...speaker,speakers:[9]}).author,'unknown');
  assert.equal(check('Tea',{...speaker,overlap:true}).author,'unknown');
  assert.equal(check('Can I have one...').end,'uncertain');
  assert.equal(check('Can I have one, sorry, two towels?').end,'uncertain');
  assert.equal(check('Can I have two towels?').end,'complete');
});

import * as v2 from '@voice/voice-protocol/course-v2';
test('live input and grant schemas cannot cross v1 or select arbitrary synthesis text',()=>{
  assert.deepEqual(JSON.parse(readFileSync(new URL('../../../packages/voice-protocol/course-v2.schema.json',import.meta.url),'utf8')),z.toJSONSchema(v2.courseEvent));
  const request={type:'course.v2.speak',requestId:'r',deliveryId:'d',contentRev:'h'};
  assert.ok(v2.courseControl.safeParse(request).success);
  assert.equal(courseControl.safeParse(request).success,false);
  assert.equal(v2.courseControl.safeParse({...request,text:'inject'}).success,false);
  const grant={...request,callId:'c',playbackId:'p',generation:1,scopeRev:'s',seq:1};
  assert.ok(v2.courseEvent.safeParse(grant).success);
  for(const patch of [{inputRev:0},{seq:0},{contentRev:''},{requestId:''},{playbackId:''}])
    assert.equal(v2.courseEvent.safeParse({...grant,...patch}).success,false);
});
