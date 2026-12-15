// node --import tsx scripts/check-tatiana-loops.mjs — local bank only.
import {readFileSync} from 'node:fs';
import {PcmLoopDetector} from '../services/voice-api/src/providers/pcm-loop.ts';
import {readPack} from '../services/voice-api/src/reaction-pack.ts';

const clips=readPack('projects/voice-demo/phrases/tatiana.json');
let clean=0,flags=0,pairs=0,hits=0,seconds=0,cpuMs=0;
const costs=[];
for(const phrase of clips){
  const recording=phrase.recordings?.find(r=>r.voice==='voice_3132');
  if(!recording)continue;
  const wav=readFileSync('projects/voice-clips/'+recording.file);
  if(wav.readUInt32LE(24)!==24000)throw Error('expected 24kHz');
  const bytes=wav.subarray(44);
  const detector=new PcmLoopDetector();
  let hit;
  for(let i=0;i<bytes.length;i+=4800){
    const t=performance.now();
    hit=detector.push(bytes.subarray(i,i+4800));
    const ms=performance.now()-t;
    costs.push(ms);cpuMs+=ms;
  }
  clean++;seconds+=bytes.length/48000;
  if(hit){flags++;continue;}
  // Copy 360 ms around the most energetic part with a 53 ms gap and lower volume.
  if(bytes.length<17280)continue;
  let peak=0;
  for(let i=2;i<bytes.length;i+=2)if(Math.abs(bytes.readInt16LE(i))>Math.abs(bytes.readInt16LE(peak)))peak=i;
  const start=Math.min(bytes.length-17280,Math.max(0,peak-8640));
  const echo=Buffer.from(bytes.subarray(start,start+17280));
  for(let i=0;i<echo.length;i+=2)echo.writeInt16LE(Math.round(echo.readInt16LE(i)*0.45),i);
  pairs++;
  const edited=Buffer.concat([bytes.subarray(0,start+17280),Buffer.alloc(2544),echo,bytes.subarray(start+17280)]);
  if(new PcmLoopDetector().push(edited)?.lagMs===413)hits++;
}
costs.sort((a,b)=>a-b);
console.log({clean,flags,pairs,hits,seconds,cpuMs,packetP95ms:costs[Math.floor(costs.length*.95)]});
if(!clean||flags||!pairs||hits/pairs<.95)process.exitCode=1;
