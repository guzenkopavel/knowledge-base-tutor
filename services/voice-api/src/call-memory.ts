import { MemoryDelivery, type TurnDelivery } from './memory-delivery.ts';
import type { ProductAdmission, ProductScope } from './product-access.ts';
import type { ProfileEndpoint } from './profile-client.ts';
import { readPastQuote, openMemorySession, type MemoryContact, type MemorySession } from './memory-client.ts';
import type { MemoryJournal } from './memory-journal.ts';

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
  // Opt in only on a Memory deployment with profile integration disabled.
  read?:Readonly<{profileIntegration:false;mode?:'address'|'context';recall?:boolean}>;
  outputAgent?:string;
  // Only a trusted product can attest a private input. A diarization label is not authentication.
  verifiedAuthor:(input:FinalInput)=>string|null;
  report:(outcome:WriteOutcome)=>void;
}>;
export type MemoryPolicy=(scope:ProductScope,characterId:string,callId:string)=>MemoryBinding|null;

export interface CallMemory {
  verified?:(input:FinalInput)=>boolean;
  delivery?:MemoryDelivery;
  recall?:(input:FinalInput,topic:string,signal:AbortSignal)=>Promise<{text?:string;current:()=>boolean;dispose:()=>void}>;
  preferences?:(input:FinalInput,signal:AbortSignal)=>Promise<{
    address?:'formal'|'familiar'|'conflict';current:()=>boolean;dispose:()=>void;
  }>;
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

export function bindCallMemory(policy:MemoryPolicy,admission:ProductAdmission,characterId:string,callId:string):CallMemory|undefined{
  const {scope}=admission;
  if(!scope.subjectId||scope.audience.length!==1||!admission.current())return;
  const binding=policy(scope,characterId,callId);
  if(!binding||(!binding.write&&!binding.read))return;
  if(binding.read&&(binding.read.profileIntegration!==false||
    (binding.read.mode!==undefined&&!['address','context'].includes(binding.read.mode))))
    throw new Error('Invalid pair reading configuration');
  const {endpoint,journal,contact}=binding;
  if(contact.characterId!==characterId||contact.audience!=='private'||contact.sceneId!==null)
    throw new Error('Memory contact does not match the selected character');
  const openedAt=new Date().toISOString();
  const opening=openMemorySession(endpoint,admission,contact,'open.'+callId).catch(()=>null);
  const lane=JSON.stringify([scope.applicationId,scope.tenantId,scope.subjectId,characterId,contact.relationId,
    contact.channelId,contact.branchId]);
  let pending=0;
  function report(turnId:number,status:WriteOutcome['status'],group?:string,kind:WriteOutcome['kind']='input'){
    try{binding!.report({callId,turnId,kind,status,...(group?{group}:{})});}catch{/* Observer failure cannot stop speech. */}
  }
  async function save(input:FinalInput,text:string,at:string,output?:TurnDelivery){
    const kind=output?'delivery':'input';
    const {turnId,modality}=input;
    let group:string|undefined;
    try{
      const session:MemorySession|null=await opening;
      if(!session){report(turnId,'failed',undefined,kind);return;}
      if(!session.access.write||!admission.current()){report(turnId,'skipped',undefined,kind);return;}
      const job=output?await journal.reserveDelivery(admission,session,callId,binding!.outputAgent!,output):
        await journal.reserve(admission,session,{callId,turnId:String(turnId),
        sourceId:'input.'+turnId,sourceRevision:1,at,modality,text});
      group=job.group;
      if(job.status==='pending')await enqueue(journal,lane,()=>journal.flush(endpoint,admission,session,job.group));
      report(turnId,job.status==='blocked'||job.status==='revoked'?'incomplete':'complete',group,kind);
    }catch{report(turnId,group?'incomplete':'failed',group,kind);}
    finally{pending--;}
  }
  const delivery=binding.write&&binding.outputAgent?new MemoryDelivery(output=>{
    if(pending>=32){report(output.turnId,'failed',undefined,'delivery');return;}
    pending++;
    void save(output,'',new Date().toISOString(),output);
  }):undefined;
  const verified=(input:FinalInput)=>admission.current()&&input.speaker!=='guest'&&input.speaker!=='unknown'&&
    binding.verifiedAuthor(Object.freeze({...input}))===scope.subjectId;
  const preferences:CallMemory['preferences']=binding.read?async(input,signal)=>{
    if(signal.aborted||!verified(input))throw new Error('Unverified author');
    const session=await opening;
    if(!session||signal.aborted)throw new Error('Unavailable');
    return journal.preferences(endpoint,admission,session,callId,input.turnId,signal,binding.read?.mode??'context');
  }:undefined;
  const recall:CallMemory['recall']=binding.read?.recall===true?async(input,topic,signal)=>{
    if(signal.aborted||!verified(input))throw new Error('Unverified author');
    const session=await opening;
    if(!session||signal.aborted||!verified(input))throw new Error('Unavailable');
    // Unlike address-only reads, old messages require the full group barrier.
    const lease=journal.readLease(admission,session);
    const combined=AbortSignal.any([signal,lease.signal]);
    signal.addEventListener('abort',lease.dispose,{once:true});
    const dispose=()=>{signal.removeEventListener('abort',lease.dispose);lease.dispose();};
    try{
      const data=await readPastQuote(endpoint,admission,session,topic,openedAt,combined);
      const current=()=>lease.current()&&data.current()&&verified(input);
      if(!current())throw new Error('Stale recall');
      return {text:data.text,current,dispose};
    }catch(error){dispose();throw error;}
  }:undefined;
  return {delivery,preferences,recall,verified,input(input,text){
    if(!binding.write)return;
    try{
      if(!verified(input)){
        report(input.turnId,'skipped');return;
      }
      if(pending>=32){report(input.turnId,'failed');return;}
      delivery?.begin(input.turnId,input.outputMode??input.modality);
      pending++;
      void save(input,text,new Date().toISOString());
    }catch{report(input.turnId,'failed');}
  }};
}
