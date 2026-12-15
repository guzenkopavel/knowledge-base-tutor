// Deterministic corpus replay. These are policy timings, never measured acoustic latency.
import {readFile, writeFile} from 'node:fs/promises';
import {ConversationPolicy, asksToYield, type PolicyContext} from '../services/voice-api/src/conversation-policy.ts';
import type {VoiceEvent} from '../services/voice-api/src/voice-input.ts';
const manifest=JSON.parse(await readFile(new URL('../KnowledgeBase/SDD/changes/natural-conversation/inputs/corpus.json',import.meta.url),'utf8'));
const results=[];
for(const sample of manifest.cases)for(let repeat=0;repeat<manifest.repetitions;repeat++){
 const policy=new ConversationPolicy();
 const context:PolicyContext={turnId:2,output:'speaking',replyHasQuestion:sample.replyHasQuestion,muted:false};
 const base={v:1 as const,callId:'policy-bench',seq:1,utteranceId:1,audioMs:0};
 const text=sample.parts.join(' '),actions:unknown[]=[];
 const step=(event:VoiceEvent|{type:'tick'},at:number)=>actions.push(...policy.step(event,context,at));
 step({...base,type:'vad',phase:'start'},1000);
 step({type:'tick'},1200);
 step({...base,type:'vad',phase:'stop',audioMs:400},1400);
 step({type:'tick'},2200);
 if(sample.kind==='noise')step({...base,type:'empty_turn'},3400);
 else {
  step({...base,type:'transcript',stable:true,text,confidence:null,startMs:null,endMs:null},3400);
  step({...base,type:'endpoint',text,reason:'smart_turn'},3401);
 }
 const submit=(actions as {type:string}[]).some(a=>a.type==='submit');
 const cancel=(actions as {type:string}[]).some(a=>a.type==='cancel');
 const expected=sample.expected;
 const passed=expected==='ignore'?!submit&&!cancel:expected==='yield'?cancel&&asksToYield(text):submit&&cancel;
 results.push({id:sample.id,repeat,expected,passed,actions,scope:sample.kind==='other_speaker'?'requires speaker evidence; policy-only diagnostic':'synthetic event timing, not audio'});
}
const report={at:new Date().toISOString(),kind:'policy-only',total:results.length,passed:results.filter(x=>x.passed).length,results};
if(!process.argv[2])throw new Error('Provide report path');
await writeFile(process.argv[2],JSON.stringify(report,null,2)+'\n');
console.log(JSON.stringify({kind:report.kind,total:report.total,passed:report.passed}));
