// Compare completed --ordinary-latency runs. Pass pairs of files, control first
// regardless of execution order. A truncated run must never silently pass.
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';

const paths=process.argv.slice(2);
assert.ok(paths.length && paths.length%2===0,'Expected control.jsonl memory.jsonl [control.jsonl memory.jsonl ...]');
assert.equal(new Set(paths).size,paths.length,'Do not repeat files');
const samples=new Map([[1,[]],[3,[]]]);

function read(path,withMemory){
  const rows=new Map();
  for(const line of readFileSync(path,'utf8').trim().split('\n')){
    const r=JSON.parse(line);
    const key=[r.lines,r.line,r.case].join('/');
    assert.ok(samples.has(r.lines) && Number.isInteger(r.line) && r.line>=1 && r.line<=r.lines);
    assert.ok(Number.isInteger(r.case) && r.case>=1 && r.case<=12 && !rows.has(key),key);
    assert.equal(r.outcome,'complete',key);
    assert.equal(r.missing,'none',key);
    assert.equal(r.clipPlayed,false,key);
    assert.equal(r.requests,1,key);
    assert.equal(r.degraded,withMemory?false:undefined,key);
    assert.equal(Number.isFinite(r.contextMs),withMemory,key);
    assert.ok(Number.isFinite(r.contentMs) && r.contentMs===r.firstAudioMs,key);
    rows.set(key,r);
  }
  assert.equal(rows.size,48,path);
  return rows;
}

for(let i=0;i<paths.length;i+=2){
  const control=read(paths[i],false), memory=read(paths[i+1],true);
  for(const [key,a] of control){
    const b=memory.get(key);
    samples.get(a.lines).push({off:a.contentMs,on:b.contentMs,delta:b.contentMs-a.contentMs,context:b.contextMs});
  }
}

function summary(values){
  values.sort((a,b)=>a-b);
  const half=values.length/2;
  return {median:(values[Math.floor(half)]+values[Math.ceil(half)-1])/2,
    p95:values[Math.ceil(.95*values.length)-1],min:values[0],max:values.at(-1)};
}

for(const [lines,rows] of samples){
  const ms=Object.fromEntries(['off','on','delta','context'].map(k=>[k,summary(rows.map(r=>r[k]))]));
  const pass=rows.length>=100 && ms.delta.median<=30 && ms.delta.p95<=75;
  console.log(JSON.stringify({lines,pairs:rows.length,ms,pass}));
  if(!pass)process.exitCode=1;
}
