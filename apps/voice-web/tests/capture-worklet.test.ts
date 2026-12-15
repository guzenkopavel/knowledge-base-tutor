import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';

for(const rate of [24000,44100,48000])test(`capture/reference share a 24 kHz clock at ${rate} Hz, including mute`,()=>{
 const packets:any[]=[];let Processor:any;
 class Base {port={postMessage:(event:any)=>{if(event.type==='pcm')packets.push(event);},onmessage:undefined as any};}
 runInNewContext(readFileSync(new URL('../public/capture-worklet.js',import.meta.url),'utf8'),{
  AudioWorkletProcessor:Base,sampleRate:rate,registerProcessor:(_name:string,impl:any)=>{Processor=impl;},
 });
 const p=new Processor();p.port.onmessage({data:{type:'reference',enabled:true}});
 const input=Float32Array.from({length:128},()=>.25),reference=Float32Array.from({length:128},()=>-.5);
 const blocks=Math.ceil(rate/128);
 for(let i=0;i<blocks;i++)p.process([[input],[reference]]);
 assert.ok(packets.length>=50&&packets.length<=51);
 for(const [i,packet] of packets.entries()){
  assert.equal(packet.startSample,i*480);assert.equal(packet.pcm.length,480);assert.equal(packet.reference.length,480);
  assert.ok([...packet.pcm].every(x=>x===8191));assert.ok([...packet.reference].every(x=>x===-16383));
 }
 const before=packets.length;p.port.onmessage({data:{type:'mute',muted:true}});
 for(let i=0;i<blocks;i++)p.process([[input],[reference]]);
 // The first packet can contain the tail captured before mute; subsequent
 // packets must be silent while reference and the shared clock keep running.
 for(const [i,packet] of packets.entries())assert.equal(packet.startSample,i*480);
 for(const packet of packets.slice(before+1)){assert.ok([...packet.pcm].every(x=>x===0));assert.ok([...packet.reference].every(x=>x===-16383));}
 p.port.onmessage({data:{type:'reference',enabled:false}});
 for(let i=0;i<blocks;i++)p.process([[input],[reference]]);
 assert.equal(packets.at(-1).reference,undefined);
});
