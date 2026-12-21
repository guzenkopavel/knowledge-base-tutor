// Calibrate only from independent runs of the unchanged baseline, before
// looking at the personal-memory variant. Each input is --jsonl from
// scripts/liora-route.mjs; the synthetic provider durations must match.
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';

const files=process.argv.slice(2);
assert.ok(files.length>=13,'Provide at least 13 baseline runs');
const runs=await Promise.all(files.map(async file=>{
  const rows=(await readFile(file,'utf8')).trim().split('\n').map(line=>JSON.parse(line));
  assert.equal(rows.length,32,`${file}: expected 32 turns`);
  for(const lines of [1,3])for(let n=1;n<=8;n++){
    const same=rows.filter(row=>row.lines===lines&&row.case===n);
    assert.equal(same.length,lines,`${file}: incorrect scenario or load`);
    assert.ok(same.every(row=>row.outcome==='complete'&&row.reason==='glm_only'&&
      Number.isFinite(row.firstAudioMs)&&Number.isFinite(row.contentMs)),`${file}: incomplete turn`);
  }
  return rows;
}));
const quantile=(values,p)=>{
  const ordered=[...values].sort((a,b)=>a-b);
  assert.ok(ordered.length);
  if(p===0.5){const i=ordered.length>>1;return ordered.length%2?ordered[i]:(ordered[i-1]+ordered[i])/2;}
  return ordered[Math.ceil(p*ordered.length)-1];
};
let seed=0x5c2d817b;
const next=()=>{seed^=seed<<13;seed^=seed>>>17;seed^=seed<<5;return (seed>>>0)/4294967296;};
const iterations=5000,metrics={};
for(const lines of [1,3])for(const field of ['firstAudioMs','contentMs']){
  const source=runs.map(rows=>rows.filter(row=>row.lines===lines).map(row=>row[field]));
  const samples=source.flat(),medianDifferences=[],p95Differences=[];
  for(let n=0;n<iterations;n++){
    const left=[],right=[];
    for(let i=0;i<source.length;i++){
      left.push(...source[Math.floor(next()*source.length)]);
      right.push(...source[Math.floor(next()*source.length)]);
    }
    medianDifferences.push(Math.abs(quantile(left,.5)-quantile(right,.5)));
    p95Differences.push(Math.abs(quantile(left,.95)-quantile(right,.95)));
  }
  metrics[`${lines}:${field}`]={turns:samples.length,median:quantile(samples,.5),p95:quantile(samples,.95),
    baseline99AbsMedianDifference:quantile(medianDifferences,.99),
    baseline99AbsP95Difference:quantile(p95Differences,.99)};
}
console.log(JSON.stringify({version:1,method:'two independent resamples of complete baseline runs; nearest-rank p95; 99th percentile of absolute differences',
  seed:'5c2d817b',iterations,files,metrics,limitation:'synthetic providers; not live voice, not a release verdict'},null,2));
