import test from 'node:test';
import assert from 'node:assert/strict';
import {PcmLoopDetector} from '../src/providers/pcm-loop.ts';

function signal(length:number,f:(n:number)=>number){
  const b=Buffer.alloc(length*2);
  for(let i=0;i<length;i++)b.writeInt16LE(Math.round(f(i)),i*2);
  return b;
}
test('loop detection survives a shifted attenuated echo, arbitrary packet boundaries and ring wrap',()=>{
  const length=7361;
  let seed=5;
  const speech=signal(length,i=>{
    seed=(Math.imul(seed,1664525)+1013904223)>>>0;
    return (seed/2**32-0.5)*(7000+5500*Math.sin(i/540));
  });
  const echo=signal(length,i=>speech.readInt16LE(i*2)*0.45);
  const bytes=Buffer.concat([Buffer.alloc(96002),speech,Buffer.alloc(912),echo]);
  for(const width of [478,4800,bytes.length]){
    const detector=new PcmLoopDetector();
    let hit;
    for(let i=0;i<bytes.length;i+=width)hit=detector.push(bytes.subarray(i,i+width));
    assert.equal(hit?.lagMs,Math.round((length+456)/24));
  }
});
test('ignore silence, constant tone, impulse, quiet modulation and non-repeating noise',()=>{
  let seed=1;
  for(const audio of [Buffer.alloc(200000),signal(48000,i=>5000*Math.sin(i*Math.PI/60)),
    signal(48000,i=>i%8000===0?25000:0),signal(48000,i=>80*Math.sin(i/20)*Math.sin(i/300)),
    signal(48000,()=>{seed=(Math.imul(seed,1664525)+1013904223)>>>0;return (seed/2**32-0.5)*20000;})]){
    assert.equal(new PcmLoopDetector().push(audio),undefined);
  }
});
