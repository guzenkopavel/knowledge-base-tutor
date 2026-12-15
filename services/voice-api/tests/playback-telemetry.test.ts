import test from 'node:test';import assert from 'node:assert/strict';
import {PlaybackTelemetry} from '../src/playback-telemetry.ts';
import {startMessageSchema,playbackReferenceSchema} from '@voice/voice-protocol';
test('cursor cannot claim unsent sound, regress, replay or alter another source',()=>{
 const t=new PlaybackTelemetry(24000);
 const source={kind:'reply' as const,turnId:1,segmentId:0};
 t.issue({type:'audio',...source,pcm:Buffer.alloc(48000).toString('base64'),sampleRate:24000,text:'Ответ'});
 const cursor={type:'playback_cursor' as const,seq:1,source,playedSamples:12000,sampleRate:24000,reason:'pause' as const};
 assert.ok(t.cursor(cursor));assert.equal(t.cursor(cursor),false);
 assert.equal(t.cursor({...cursor,seq:2,playedSamples:30000}),false);
 assert.equal(t.cursor({...cursor,seq:2,playedSamples:10000}),false);
 assert.equal(t.cursor({...cursor,seq:2,source:{...source,turnId:2}}),false);
 assert.equal(t.heard.get('reply:1:0')?.played,12000);
});
test('capture/reference bound memory windows and record unknown gaps, not zeros',()=>{
 const gaps:string[]=[];const t=new PlaybackTelemetry(24000,name=>gaps.push(name));
 assert.ok(t.capture(0,Buffer.alloc(960)));assert.ok(t.capture(960,Buffer.alloc(960)));
 assert.deepEqual(gaps,['capture.gap']);
 assert.equal(t.capture(0,Buffer.alloc(960)),false);
 assert.equal(t.reference(1,0,Buffer.alloc(4802)),false);
 assert.ok(t.reference(1,0,Buffer.alloc(960)));assert.ok(t.reference(2,960,Buffer.alloc(960)));
 assert.equal(t.reference(2,1440,Buffer.alloc(960)),false);
 assert.ok(gaps.includes('reference.gap'));
 assert.equal(playbackReferenceSchema.safeParse({type:'playback_reference',seq:1,startSample:0,pcm:'!!!'}).success,false);
});
test('old start still accepted, new telemetry is explicit and bounded',()=>{
 const old={type:'start',mode:'voice',sampleRate:24000};
 assert.ok(startMessageSchema.safeParse(old).success);
 assert.ok(startMessageSchema.safeParse({...old,playbackTelemetry:1}).success);
 assert.equal(startMessageSchema.safeParse({...old,playbackTelemetry:2}).success,false);
});
test('alignment snapshot uses actual played samples and a bounded intact PCM ring',()=>{
 const t=new PlaybackTelemetry(24000),source={kind:'reply' as const,turnId:1,segmentId:0};
 const issue=(id:number,seconds:number)=>t.issue({type:'audio',turnId:1,segmentId:id,pcm:Buffer.alloc(seconds*48000).toString('base64'),sampleRate:24000,text:'Длинный ответ.'});
 issue(0,8);
 assert.equal(t.snapshot(1,0),undefined,'no cursor means no heard audio');
 t.cursor({type:'playback_cursor',seq:1,source,playedSamples:12000,sampleRate:24000,reason:'pause'});
 assert.equal(t.snapshot(1,0)?.played,12000);
 assert.equal(t.snapshot(1,0)?.pcm.length,8*48000);
 issue(1,8);issue(2,8);
 assert.equal(t.snapshot(1,0),undefined,'evicted prefix must not be reconstructed');
 t.clear();assert.equal(t.snapshot(1,0),undefined);
});
test('idle playback PCM expires by wall clock even if no new audio arrives',()=>{
 let now=0;const t=new PlaybackTelemetry(24000,()=>{},()=>now);
 t.issue({type:'audio',turnId:1,segmentId:0,pcm:Buffer.alloc(48000).toString('base64'),sampleRate:24000,text:'Ответ.'});
 t.cursor({type:'playback_cursor',seq:1,source:{kind:'reply',turnId:1,segmentId:0},playedSamples:12000,sampleRate:24000,reason:'pause'});
 assert.ok(t.snapshot(1,0));now=20000;
 assert.equal(t.snapshot(1,0),undefined);
 assert.equal(t.heard.get('reply:1:0')?.played,12000,'only bounded metadata survives PCM expiry');t.clear();
});
