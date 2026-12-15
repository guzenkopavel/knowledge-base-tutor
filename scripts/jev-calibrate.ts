// Offline only. Accept isolated, single-line browser controls, never /diagnostics/latest.
import {readFileSync} from 'node:fs';
import {pathToFileURL} from 'node:url';
import {forecastMs,type JevRoute} from '../services/voice-api/src/jev-timing.ts';
import type {TurnSummary} from '../services/voice-api/src/turn-summary.ts';

type Summary=ReturnType<TurnSummary['snapshot']>;
type Batch={inputs:{key:string}[];summary:Summary};

export function baseline(batches:Batch[]){
  const seen=new Set<string>();
  const samples:Record<JevRoute,number[]>={parallel:[],reasoner:[]};
  for(const {inputs,summary} of batches){
    if(inputs.length!==6||summary.dropped||summary.turns.length!==6)
      throw Error('Expected six control inputs with exactly one turn each');
    for(const [i,row] of summary.turns.entries()){
      const {key}=inputs[i];
      if(!/^[12]-[1-6]$/.test(key)||seen.has(key))throw Error('Incorrect or repeated control input');
      seen.add(key);
      const {at,submissionRoute:route}=row;
      if(row.timingMode!=='shadow'||row.timing!=='uncalibrated'||row.load!==1||
         row.outcome!=='complete'||row.missing!=='none'||row.reason!=='smart_turn'||
         at['tts.prepared']===undefined||row.route!=='glm'||
         (route!=='parallel'&&route!=='reasoner'))continue;
      const duration=at['tts.first_pcm']-at.submit;
      if(Number.isSafeInteger(duration)&&duration>0&&duration<=60000)samples[route].push(duration);
    }
  }
  const groups=[];
  for(const route of ['parallel','reasoner'] as const){
    const group={stage:'submit',route,load:1,samplesMs:samples[route]};
    if(forecastMs(JSON.stringify([group]),route,1)!==undefined)groups.push(group);
  }
  if(!groups.length)throw Error('No matching group with at least six valid controls');
  return groups;
}

if(process.argv[1]&&pathToFileURL(process.argv[1]).href===import.meta.url){
  const batches=process.argv.slice(2).map(label=>{
    if(!/^[-\w]+$/.test(label))throw Error('Expected calibration run name');
    const dir='output/playwright/dialogue/calibration/'+label+'/';
    const inputs=JSON.parse(readFileSync(dir+'inputs.json','utf8'));
    const id=inputs[0]?.key?.[0];
    if(id!=='1'&&id!=='2')throw Error('Unknown control series');
    return {inputs,summary:JSON.parse(readFileSync(dir+id+'.json','utf8'))};
  });
  console.log(JSON.stringify(baseline(batches)));
}
