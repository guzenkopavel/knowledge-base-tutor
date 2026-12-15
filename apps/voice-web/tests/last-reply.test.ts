import test from 'node:test';
import assert from 'node:assert/strict';
import {LastReply} from '../src/last-reply.ts';

test('local reply excludes Jev, honors deletion and forgets the previous call',()=>{
  const r=new LastReply(),pcm=new Int16Array(2400);
  const accept=(turnId:number,segmentId=0)=>r.accept({turnId,segmentId,sampleRate:24000},pcm);
  accept(1,-1);assert.equal(r.available,false);
  accept(1);accept(1,1);r.finish(1);
  assert.equal(r.duration,0.2);assert.equal(r.partial,false);
  accept(2,-1);assert.equal(r.duration,0.2);
  accept(2);r.finish(1);assert.equal(r.duration,0.1);assert.equal(r.partial,true);
  r.discard();accept(2,1);assert.equal(r.available,false);
  r.reset();accept(2);assert.equal(r.available,true);
});
test('mark a bounded tail as partial even after segment delivery',()=>{
  const r=new LastReply();
  for(let i=0;i<610;i++)r.accept({turnId:3,segmentId:0,sampleRate:24000},new Int16Array(2400));
  r.finish(3);assert.ok(Math.abs(r.duration-60)<0.001);assert.ok(r.partial);
});
