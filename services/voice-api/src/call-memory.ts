import { MemoryDelivery, type TurnDelivery } from './memory-delivery.ts';
import type { MemoryEditAction } from '@voice/voice-protocol';
import type { ProductAdmission, ProductScope } from './product-access.ts';
import type { ProfileEndpoint } from './profile-client.ts';
import { readPastQuote, openMemorySession, memoryTurnId, planFollowup, readInterviewOutcome, readStory, storyQuestion,
  type InterviewOutcome, type MemoryContact, type MemorySession, type RecallPeriod, type RecallSource, type RecallDescription, type StoryLookup } from './memory-client.ts';
import type { FollowupEvidence, MemoryJournal } from './memory-journal.ts';
import { interviewFollowup } from './interview-plan.ts';

export type FinalInput = Readonly<{
  turnId:number;
  utteranceId?:number;
  modality:'voice'|'text';
  outputMode?:'voice'|'text';
  speaker?:'guest'|'unknown'|'primary';
}>;
export type WriteOutcome = Readonly<{
  callId:string;
  turnId:number;
  group?:string;
  kind:'input'|'delivery';
  status:'skipped'|'failed'|'incomplete'|'complete';
}>;
export type MemoryBinding = Readonly<{
  endpoint:ProfileEndpoint;
  journal:MemoryJournal;
  contact:MemoryContact;
  write:boolean;
  // Preparation is performed asynchronously before opening the memory session;
  // the conversation itself is never held until this work completes.
  prepare?:(admission:ProductAdmission)=>Promise<void>;
  // The personal route is separate: legacy modes still require no delegation.
  read?:Readonly<{profileIntegration:false;mode?:'address'|'context';recall?:boolean}|
    {profileIntegration:true;mode:'personal-address';recall?:boolean}>;
  outputAgent?:string;
  followup?:boolean;
  stories?:boolean;
  // Only a trusted product can attest a private input. A diarization label is not authentication.
  verifiedAuthor:(input:FinalInput)=>string|null;
  report:(outcome:WriteOutcome)=>void;
}>;
export type MemoryPolicy=(scope:ProductScope,characterId:string,callId:string)=>MemoryBinding|null;

type Recall=(input:FinalInput,topic:string,signal:AbortSignal,period?:RecallPeriod,acceptsText?:(text:string,saidAt:string)=>boolean,description?:RecallDescription)=>
  Promise<{text?:string;ambiguous?:boolean;sources?:readonly RecallSource[];incomplete?:boolean;current:()=>boolean;dispose:()=>void}>;

export interface CallMemory {
  verified?:(input:FinalInput)=>boolean;
  delivery?:MemoryDelivery;
  recall?:Recall;
  recallSimilar?:Recall;
  recallHybrid?:Recall;
  recallRelated?:Recall;
  recallCurrent?:Recall;
  story?:(input:FinalInput,topic:StoryLookup,signal:AbortSignal)=>Promise<
    Awaited<ReturnType<typeof readStory>> & {dispose:()=>void}>;
  askStory?:(input:FinalInput,topic:string,signal:AbortSignal)=>Promise<string|undefined>;
  followup?:(input:FinalInput,signal:AbortSignal)=>Promise<boolean>;
  interviewOutcome?:(input:FinalInput,signal:AbortSignal,period?:RecallPeriod)=>Promise<{
    outcome:InterviewOutcome|'none'|'unknown'|'ambiguous'|'partial';current:()=>boolean;dispose:()=>void;
  }>;
  preferences?:(input:FinalInput,signal:AbortSignal)=>Promise<{
    address?:'formal'|'familiar'|'conflict';current:()=>boolean;dispose:()=>void;
  }>;
  profileLease?:(input:FinalInput,signal:AbortSignal)=>Promise<{signal:AbortSignal;current:()=>boolean;dispose:()=>void}>;
  edit?:(turnId:number,action:MemoryEditAction)=>Promise<boolean>|undefined;
  awaitingReply?:()=>boolean;
  skipInput?:()=>void;
  input(input:FinalInput,text:string):void;
}

/** One bounded lane per contact across concurrent calls in the single-owner pilot.
 * The queue contains no text. It only references groups already reserved in the journal. */
const queues=new WeakMap<MemoryJournal,Map<string,{tail:Promise<void>;size:number}>>();
function enqueue(journal:MemoryJournal,contact:string,work:()=>Promise<void>):Promise<void>{
  let lanes=queues.get(journal);
  if(!lanes){lanes=new Map();queues.set(journal,lanes);}
  const lane=lanes.get(contact)??{tail:Promise.resolve(),size:0};
  if(lane.size>=32)return Promise.reject();
  lanes.set(contact,lane);
  lane.size++;
  const result=lane.tail.then(work);
  lane.tail=result.catch(()=>{}).finally(()=>{if(!--lane.size)lanes.delete(contact);});
  return result;
}

export function bindCallMemory(policy:MemoryPolicy,admission:ProductAdmission,characterId:string,callId:string,
  observer?:{ready:(status:'ready'|'unavailable')=>void;write:(outcome:WriteOutcome)=>void}):CallMemory|undefined{
  const {scope}=admission;
  if(!scope.subjectId||scope.audience.length!==1||!admission.current())return;
  const binding=policy(scope,characterId,callId);
  if(!binding||(!binding.write&&!binding.read))return;
  if(binding.read&&!((binding.read.profileIntegration===false&&
    (binding.read.mode===undefined||['address','context'].includes(binding.read.mode)))||
    (binding.read.profileIntegration===true&&binding.read.mode==='personal-address')))
    throw new Error('Invalid pair reading configuration');
  const {endpoint,journal,contact}=binding;
  if(contact.characterId!==characterId||contact.audience!=='private'||contact.sceneId!==null)
    throw new Error('Memory contact does not match the selected character');
  const openedAt=new Date().toISOString();
  const opening=(binding.prepare
    ?Promise.resolve().then(()=>binding.prepare!(admission)).then(()=>{
      if(!admission.current()||admission.signal.aborted)throw new Error('Access revoked');
      return openMemorySession(endpoint,admission,contact,'open.'+callId);
    })
    :openMemorySession(endpoint,admission,contact,'open.'+callId)).catch(()=>null);
  if(observer)void opening.then(session=>observer.ready(session?'ready':'unavailable')).catch(()=>{});
  const lane=JSON.stringify([scope.applicationId,scope.tenantId,scope.subjectId,characterId,contact.relationId,
    contact.channelId,contact.branchId]);
  const canEdit=binding.read?.mode==='personal-address'&&scope.actions.includes('memory.manage');
  type Source={input:FinalInput;at:string;session:MemorySession;group:string;action?:MemoryEditAction};
  const sources=new Map<number,Source>();
  const outputs=new Map<number,string>();
  const outputWrites=new Map<number,Promise<void>>();
  const suppressedOutputs=new Set<number>();
  const followupAttempts=new Map<number,string>();
  const storyAttempts=new Map<number,{id:string;text:string}>();
  let pendingReply:{evidence:FollowupEvidence;until:number}|undefined;
  const remember=(collection:Map<number,Source>|Map<number,string>|Set<number>)=>{
    if(collection.size>256)collection.delete(collection.keys().next().value!);
  };
  let pending=0;
  let hasInput=false;
  function report(turnId:number,status:WriteOutcome['status'],group?:string,kind:WriteOutcome['kind']='input'){
    const outcome={callId,turnId,kind,status,...(group?{group}:{})};
    try{binding!.report(outcome);}catch{/* Observer failure cannot stop speech. */}
    try{observer?.write(outcome);}catch{/* A lost client cannot stop saving. */}
  }
  async function save(input:FinalInput,text:string,at:string,output?:TurnDelivery,followup?:FollowupEvidence){
    const kind=output?'delivery':'input';
    const {turnId,modality}=input;
    let group:string|undefined;
    try{
      const session:MemorySession|null=await opening;
      if(!session){report(turnId,'failed',undefined,kind);return;}
      if(!session.access.write||!admission.current()){report(turnId,'skipped',undefined,kind);return;}
      if(output&&suppressedOutputs.has(turnId)){report(turnId,'skipped',undefined,kind);return;}
      const job=output?await journal.reserveDelivery(admission,session,callId,binding!.outputAgent!,output,at,followup):
        await journal.reserve(admission,session,{callId,turnId:String(turnId),
        sourceId:'input.'+turnId,sourceRevision:1,at,modality,text},followup);
      group=job.group;
      if(canEdit&&output){outputs.set(turnId,group);remember(outputs);}
      if(job.status==='pending')await enqueue(journal,lane,()=>journal.flush(endpoint,admission,session,job.group));
      if(job.status==='blocked'||job.status==='revoked'){report(turnId,'incomplete',group,kind);return;}
      if(canEdit&&!output){sources.set(turnId,{input,at,session,group});remember(sources);}
      report(turnId,'complete',group,kind);
    }catch{report(turnId,group?'incomplete':'failed',group,kind);}
    finally{pending--;}
  }
  const delivery=binding.write&&binding.outputAgent?new MemoryDelivery(output=>{
    const attempt=followupAttempts.get(output.turnId);
    followupAttempts.delete(output.turnId);
    const story=storyAttempts.get(output.turnId);
    storyAttempts.delete(output.turnId);
    if(pending>=32){report(output.turnId,'failed',undefined,'delivery');return;}
    let followup:FollowupEvidence|undefined;
    if(story&&output.question?.text===story.text){
      const {start,end}=output.question;
      followup={op:'confirm',attemptId:story.id,turnId:memoryTurnId(callId,output.turnId),story:true,span:{start,end}};
      pendingReply={evidence:{...followup,op:'reply'},until:Date.now()+180_000};
    }else if(attempt&&output.question?.start===0&&output.question.text===interviewFollowup&&output.answer?.text===interviewFollowup){
      followup={op:'confirm',attemptId:attempt,turnId:memoryTurnId(callId,output.turnId)};
      pendingReply={evidence:{...followup,op:'reply'},until:Date.now()+180_000};
    }
    pending++;
    const writing=journal.trackWrite(save(output,'',new Date().toISOString(),output,followup));
    if(canEdit||binding.stories){
      outputWrites.set(output.turnId,writing);
      void writing.finally(()=>outputWrites.delete(output.turnId));
    }
  }):undefined;
  const edit:CallMemory['edit']=canEdit?(turnId,action)=>{
    const source=sources.get(turnId);
    if(!source||!admission.current()||pending>=32||
      source.action&&(source.action.kind!==action.kind||
        source.action.kind==='replace'&&action.kind==='replace'&&source.action.text!==action.text))return;
    source.action=action;
    suppressedOutputs.add(turnId);remember(suppressedOutputs);
    return journal.trackWrite(Promise.resolve(outputWrites.get(turnId)).then(()=>enqueue(journal,lane,async()=>{
      const {session,group,input,at}=source;
      await journal.revoke(endpoint,admission,session,group);
      const output=outputs.get(turnId);
      if(output){await journal.revoke(endpoint,admission,session,output);outputs.delete(turnId);}
      if(action.kind==='forget'){sources.delete(turnId);return;}
      const replacement=await journal.replace(endpoint,admission,session,group,{
        callId,at,modality:input.modality,turnId:String(turnId),sourceId:'input.'+turnId,sourceRevision:1,text:action.text,
      });
      if(replacement.status==='pending')await journal.flush(endpoint,admission,session,replacement.group);
      else if(replacement.status!=='complete')throw new Error('Memory correction not saved');
      source.group=replacement.group;source.action=undefined;
    })).then(()=>true,()=>false));
  }:undefined;
  const verified=(input:FinalInput)=>admission.current()&&input.speaker!=='guest'&&input.speaker!=='unknown'&&
    binding.verifiedAuthor(Object.freeze({...input}))===scope.subjectId;
  const preferences:CallMemory['preferences']=binding.read?async(input,signal)=>{
    if(signal.aborted||!verified(input))throw new Error('Unverified author');
    const session=await opening;
    if(!session||signal.aborted)throw new Error('Unavailable');
    return journal.preferences(endpoint,admission,session,callId,input.turnId,signal,binding.read?.mode??'context');
  }:undefined;
  const verifiedSession=async(input:FinalInput,signal:AbortSignal)=>{
    if(signal.aborted||!verified(input))throw new Error('Unverified author');
    const session=await opening;
    if(!session||signal.aborted||!verified(input))throw new Error('Unavailable');
    return session;
  };
  const historyLease=(session:MemorySession,signal:AbortSignal)=>{
    // Unlike address-only reads, old messages require the full group barrier.
    signal.throwIfAborted();
    const lease=journal.readLease(admission,session);
    const combined=AbortSignal.any([signal,lease.signal]);
    signal.addEventListener('abort',lease.dispose,{once:true});
    const dispose=()=>{signal.removeEventListener('abort',lease.dispose);lease.dispose();};
    return {signal:combined,current:()=>!combined.aborted&&lease.current(),dispose};
  };
  const profileLease:CallMemory['profileLease']=binding.read?.mode==='personal-address'?async(input,signal)=>
    historyLease(await verifiedSession(input,signal),signal):undefined;
  const personalRecall=binding.read?.mode==='personal-address';
  const readRecall=(options?:{semanticOnly?:boolean;onlyUnique?:boolean;currentSession?:boolean;hybrid?:boolean}):Recall=>async(input,topic,signal,period,acceptsText,description)=>{
    const session=await verifiedSession(input,signal);
    const lease=historyLease(session,signal);
    try{
      const before=options?.currentSession?new Date().toISOString():openedAt;
      const data=await readPastQuote(endpoint,admission,session,topic,before,lease.signal,
        {period,sameContact:personalRecall,acceptsText,description:binding.stories?description:undefined,...options});
      const current=()=>lease.current()&&data.current()&&verified(input);
      if(!current())throw new Error('Stale recall');
      return {...data,current,dispose:lease.dispose};
    }catch(error){lease.dispose();throw error;}
  };
  const recall=binding.read?.recall===true?readRecall():undefined;
  const recallSimilar=recall&&personalRecall?readRecall({semanticOnly:true}):undefined;
  const recallHybrid=recall&&personalRecall?readRecall({hybrid:true,onlyUnique:true}):undefined;
  const recallRelated=recall&&personalRecall?readRecall({onlyUnique:true}):undefined;
  const recallCurrent=recall&&personalRecall?readRecall({currentSession:true,onlyUnique:true}):undefined;
  const followup:CallMemory['followup']=binding.followup&&personalRecall&&delivery?async(input,signal)=>{
    const session=await verifiedSession(input,signal);
    const lease=historyLease(session,signal);
    let attempt:string|undefined;
    let issued=false;
    const turn=memoryTurnId(callId,input.turnId);
    try{
      const result=await planFollowup(endpoint,admission,session,turn,{op:'claim'},lease.signal);
      if(result.status!=='held')return false;
      attempt=result.attempt_id;
      if(!lease.current()||!verified(input))return false;
      issued=(await planFollowup(endpoint,admission,session,turn,{op:'issue',attempt_id:attempt},lease.signal)).status==='issued';
      if(!issued||!lease.current()||!verified(input))return false;
      followupAttempts.set(input.turnId,attempt);
      remember(followupAttempts);
      return true;
    }finally{
      lease.dispose();
      if(attempt&&!issued)void planFollowup(endpoint,admission,session,turn,{op:'release',attempt_id:attempt}).catch(()=>{});
    }
  }:undefined;
  const interviewOutcome:CallMemory['interviewOutcome']=recall&&personalRecall?async(input,signal,period)=>{
    const session=await verifiedSession(input,signal);
    const lease=historyLease(session,signal);
    try{
      const result=await readInterviewOutcome(endpoint,admission,session,memoryTurnId(callId,input.turnId),
        period,lease.signal,!!followup);
      const current=()=>lease.current()&&verified(input);
      if(!current())throw new Error('Stale interview outcome');
      const outcome=result.status==='outcome'?result.outcome:result.status;
      return {outcome,
        current,dispose:lease.dispose};
    }catch(error){lease.dispose();throw error;}
  }:undefined;
  const story:CallMemory['story']=binding.stories&&personalRecall?async(input,topic,signal)=>{
    // A question can arrive just after playback while its receipt is still
    // being committed. Keep the full history fence and the caller's deadline.
    if(typeof topic!=='string'&&outputWrites.size)await Promise.all(outputWrites.values());
    const session=await verifiedSession(input,signal);
    const lease=historyLease(session,signal);
    try{
      const data=await readStory(endpoint,admission,session,topic,memoryTurnId(callId,input.turnId),lease.signal);
      const current=()=>lease.current()&&verified(input)&&data.current();
      if(!current())throw new Error('Stale story');
      return {...data,current,dispose:lease.dispose};
    }catch(error){lease.dispose();throw error;}
  }:undefined;
  const askStory:CallMemory['askStory']=story&&binding.followup&&delivery?async(input,topic,signal)=>{
    const session=await verifiedSession(input,signal);
    const lease=historyLease(session,signal),turn=memoryTurnId(callId,input.turnId);
    let attempt:string|undefined,issued=false;
    try{
      const held=await storyQuestion(endpoint,admission,session,turn,{op:'claim',topic},lease.signal);
      if(held.status!=='held')return;
      attempt=held.attempt_id;
      if(!lease.current()||!verified(input))return;
      issued=(await storyQuestion(endpoint,admission,session,turn,{op:'issue',attempt_id:attempt},lease.signal)).status==='issued';
      if(!issued||!lease.current()||!verified(input))return;
      if(storyAttempts.size>=256)storyAttempts.delete(storyAttempts.keys().next().value!);
      storyAttempts.set(input.turnId,{id:attempt,text:held.question});
      return held.question;
    }finally{
      lease.dispose();
      if(attempt&&!issued)void storyQuestion(endpoint,admission,session,turn,{op:'release',attempt_id:attempt}).catch(()=>{});
    }
  }:undefined;
  const awaitingReply=()=>!!pendingReply&&pendingReply.until>Date.now()&&admission.current();
  return {delivery,preferences,profileLease,recall,recallSimilar,recallHybrid,recallRelated,
    get recallCurrent(){return hasInput?recallCurrent:undefined;},followup,interviewOutcome,story,askStory,awaitingReply,
    verified,edit,skipInput:followup?()=>{pendingReply=undefined;}:undefined,input(input,text){
    if(!binding.write)return;
    const reply=awaitingReply()?pendingReply?.evidence:undefined;
    pendingReply=undefined;
    try{
      if(!verified(input)){
        report(input.turnId,'skipped');return;
      }
      if(pending>=32){report(input.turnId,'failed');return;}
      delivery?.begin(input.turnId,input.outputMode??input.modality);
      hasInput=true;
      pending++;
      void journal.trackWrite(save(input,text,new Date().toISOString(),undefined,reply));
    }catch{report(input.turnId,'failed');}
  }};
}
