import type { TurnDelivery } from './memory-delivery.ts';
import { createHash } from 'node:crypto';
import { isAbsolute } from 'node:path';
import { Worker } from 'node:worker_threads';
import type { ProductAdmission } from './product-access.ts';
import type { ProfileEndpoint } from './profile-client.ts';
import { readPairPreferences, appendMemoryPart, memoryJournalKeys, prepareMemoryInput, prepareMemoryOutput, revokeMemoryEvents, formalAddressRequest, rememberFormalAddress, type MemoryPart, type InputReceipt,
  type MemorySession, MemoryUnavailable } from './memory-client.ts';

const digest=(value:unknown)=>createHash('sha256').update(JSON.stringify(value)).digest('hex');
type Input=Parameters<typeof prepareMemoryInput>[0];
type Pending={group:string;status:'pending'|'blocked'};
type GroupStatus='pending'|'blocked'|'complete'|'revoked';
type Loaded={parts:MemoryPart[];receipts:InputReceipt[];deadline:number};
type ReadLease=Readonly<{signal:AbortSignal;current:()=>boolean;dispose:()=>void}>;
type WorkerReply={id?:number;type?:'ready'|'failed';blocked?:string[];ok?:boolean;value?:unknown};

/** Local, single-owner recovery journal for a product which controls ALL reads
 * for the subject. It must not be used as a distributed lock or as a substitute
 * for the product's authentication, permission lease, or memory policy. */
export class MemoryJournal {
  private readonly worker:Worker;
  private readonly requests=new Map<number,{resolve:(value:unknown)=>void;reject:()=>void;timer:ReturnType<typeof setTimeout>}>();
  private readonly blocked=new Set<string>();
  // A named dependency ends when that exact command or revision commits. Recovery,
  // revocation and uncertain outcomes use '*' until the worker confirms a clean subject.
  private readonly addressBlocked=new Map<string,Set<string>>();
  private readonly addressReaders=new Map<string,Set<AbortController>>();
  private readonly reserving=new Map<string,number>();
  private readonly readers=new Map<string,Set<AbortController>>();
  private readonly watching=new Map<string,{signal:AbortSignal;stop:(abort?:boolean)=>void}>();
  private readonly writing=new Set<string>();
  private next=0;private failed=false;private closed=false;
  private readonly ready:Promise<void>;
  private constructor(directory:string,private readonly ttlMs:number,maxPending:number,maxGroups:number){
    this.worker=new Worker(new URL('./memory-journal-worker.mjs',import.meta.url),
      {workerData:{directory,maxPending,maxGroups},execArgv:[]});
    this.ready=new Promise((resolve,reject)=>{
      const timer=setTimeout(()=>{this.fail();reject(new MemoryUnavailable());},5000);timer.unref();
      this.worker.on('message',(message:WorkerReply)=>{
        if(message.type==='ready'){
          clearTimeout(timer);
          if(!Array.isArray(message.blocked)||message.blocked.some(value=>typeof value!=='string')){
            this.fail();reject(new MemoryUnavailable());return;
          }
          for(const subject of message.blocked)this.blockSubject(subject);
          resolve();return;
        }
        if(message.type==='failed'){clearTimeout(timer);this.fail();reject(new MemoryUnavailable());return;}
        if(message.id===undefined)return;
        const request=this.requests.get(message.id);if(!request)return;
        clearTimeout(request.timer);this.requests.delete(message.id);
        if(message.ok)request.resolve(message.value);else request.reject();
      });
      this.worker.on('error',()=>{clearTimeout(timer);this.fail();reject(new MemoryUnavailable());});
      this.worker.on('exit',()=>{
        clearTimeout(timer);
        if(!this.closed){this.fail();reject(new MemoryUnavailable());}
      });
    });
  }
  static async open(directory:string,options:{ttlMs?:number;maxPending?:number;maxGroups?:number}={}):Promise<MemoryJournal>{
    const ttl=options.ttlMs??900_000,maxPending=options.maxPending??256,maxGroups=options.maxGroups??100_000;
    if(!isAbsolute(directory)||!Number.isInteger(ttl)||ttl<100||ttl>86_400_000||
      !Number.isInteger(maxPending)||maxPending<1||maxPending>10_000||
      !Number.isInteger(maxGroups)||maxGroups<maxPending||maxGroups>1_000_000)throw new MemoryUnavailable();
    const journal=new MemoryJournal(directory,ttl,maxPending,maxGroups);
    await journal.ready;return journal;
  }
  private invalidate(subject:string,readers=this.readers){
    for(const controller of readers.get(subject)??[])controller.abort();
    readers.delete(subject);
  }
  private blockSubject(subject:string,dependency:string|null='*'){
    this.blocked.add(subject);
    this.invalidate(subject);
    if(dependency!==null){
      const dependencies=this.addressBlocked.get(subject)??new Set<string>();
      dependencies.add(dependency);
      this.addressBlocked.set(subject,dependencies);
      this.invalidate(subject,this.addressReaders);
    }
  }
  private fail(){
    if(this.failed)return;
    this.failed=true;
    for(const subject of this.readers.keys())this.invalidate(subject);
    for(const subject of this.addressReaders.keys())this.invalidate(subject,this.addressReaders);
    for(const request of this.requests.values()){clearTimeout(request.timer);request.reject();}
    this.requests.clear();
    for(const watch of this.watching.values())watch.stop(true);
    this.watching.clear();
    void this.worker.terminate();
  }
  private async request<T>(op:string,args:unknown):Promise<T>{
    await this.ready;
    if(this.failed||this.closed)throw new MemoryUnavailable();
    if(this.requests.size>=1024){this.fail();throw new MemoryUnavailable();}
    return new Promise<T>((resolve,reject)=>{
      const id=++this.next;
      const timer=setTimeout(()=>{this.fail();reject(new MemoryUnavailable());},5000);timer.unref();
      this.requests.set(id,{resolve:value=>resolve(value as T),reject:()=>reject(new MemoryUnavailable()),timer});
      try {this.worker.postMessage({id,op,args});}catch{this.fail();reject(new MemoryUnavailable());}
    });
  }
  private adjust(subject:string,blocked:boolean,settled?:string){
    const dependencies=this.addressBlocked.get(subject);
    if(settled&&dependencies?.delete(settled)&&!dependencies.size)this.addressBlocked.delete(subject);
    if(blocked)this.blocked.add(subject);
    else if(!this.reserving.get(subject)){
      this.blocked.delete(subject);
      this.addressBlocked.delete(subject);
    }
  }
  private stillAllowed(admission:ProductAdmission){
    try {return !admission.signal.aborted&&admission.scope.expiresAt>Date.now()&&admission.current();}
    catch{return false;}
  }
  private watch(group:string,owner:string,subject:string,admission:ProductAdmission,deadline:number):AbortSignal {
    const existing=this.watching.get(group);
    if(existing)return existing.signal;
    const controller=new AbortController();
    let active=true;
    const stop=(abort=false)=>{if(!active)return;active=false;clearTimeout(timer);admission.signal.removeEventListener('abort',cancel);if(abort)controller.abort();};
    const cancel=()=>{
      if(!active)return;
      stop(true);this.watching.delete(group);this.blockSubject(subject);
      void this.request<{blocked:boolean}>('abandon',{group,owner}).then(result=>this.adjust(subject,result.blocked)).catch(()=>{});
    };
    const timer=setTimeout(cancel,Math.max(1,deadline-Date.now()));timer.unref();
    admission.signal.addEventListener('abort',cancel,{once:true});
    this.watching.set(group,{stop,signal:controller.signal});
    if(!this.stillAllowed(admission))cancel();
    return controller.signal;
  }

  /** Invalidate previous packets synchronously, before any part can be sent. */
  async reserve(admission:ProductAdmission,session:MemorySession,input:Input):Promise<Readonly<{group:string;status:GroupStatus}>>{
    return this.persist(admission,session,input,prepareMemoryInput(input));
  }
  async reserveDelivery(admission:ProductAdmission,session:MemorySession,callId:string,agent:string,delivery:TurnDelivery){
    const at=new Date().toISOString();
    return this.persist(admission,session,{callId,at,turnId:String(delivery.turnId),sourceRevision:1,
      sourceId:'output.'+delivery.turnId,modality:delivery.modality},prepareMemoryOutput(callId,agent,at,delivery));
  }
  private async persist(admission:ProductAdmission,session:MemorySession,input:Omit<Input,'text'>,parts:readonly MemoryPart[],replaces?:string){
    if(this.failed||this.closed||!session.access.write||
       (input.sourceRevision>1&&!admission.scope.actions.includes('memory.manage')))throw new MemoryUnavailable();
    const keys=memoryJournalKeys(admission,session);
    const base=digest([keys.subject,keys.contact,input.callId,input.sourceId]);
    const group='g.'+digest([base,input.sourceRevision]);
    const shapeHash=digest([input.callId,input.sourceId,input.turnId,input.at,input.modality]);
    const deadline=Math.min(Date.now()+this.ttlMs,admission.scope.expiresAt);
    this.reserving.set(keys.subject,(this.reserving.get(keys.subject)??0)+1);
    // A fresh delivery or a single non-command input cannot create or change an explicit
    // address. No such exception exists for history, revisions, replacement or split input.
    const independent=!replaces&&input.sourceRevision===1&&(
      parts.every(part=>'data' in part)||
      (parts.length===1&&'text' in parts[0]&&!formalAddressRequest(parts[0].text)));
    this.blockSubject(keys.subject,independent?null:group);
    let acknowledged:{status:GroupStatus;blocked:boolean;deadline:number}|undefined;
    try {
      const result=await this.request<{status:GroupStatus;blocked:boolean;deadline:number}>('reserve',
        {group,subject:keys.subject,owner:keys.owner,manager:keys.manager,contact:keys.contact,base,replaces,revision:input.sourceRevision,shapeHash,
          bodyHash:digest(parts),parts,deadline});
      acknowledged=result;
      if(result.status==='pending')this.watch(group,keys.owner,keys.subject,admission,result.deadline);
      if(!this.stillAllowed(admission)){
        if(result.status==='pending')await this.request('abandon',{group,owner:keys.owner}).catch(()=>{});
        throw new MemoryUnavailable();
      }
      return Object.freeze({group,status:result.status});
    } finally {
      const remaining=(this.reserving.get(keys.subject)??1)-1;
      if(remaining)this.reserving.set(keys.subject,remaining);else this.reserving.delete(keys.subject);
      if(acknowledged)this.adjust(keys.subject,acknowledged.blocked,acknowledged.status==='complete'?group:undefined);
      else this.blockSubject(keys.subject);
    }
  }

  /** Return durable groups requiring an explicit owner decision, including expired and abandoned writes. */
  async unresolved(admission:ProductAdmission,session:MemorySession):Promise<readonly string[]>{
    if(!admission.scope.actions.includes('memory.manage'))throw new MemoryUnavailable();
    const {manager,owner}=memoryJournalKeys(admission,session);
    return this.request<string[]>('unresolved',{manager,owner});
  }

  /** Fence every revision, including parts which the network never acknowledged. */
  async revoke(endpoint:ProfileEndpoint,admission:ProductAdmission,session:MemorySession,group:string):Promise<void>{
    if(!admission.scope.actions.includes('memory.manage'))throw new MemoryUnavailable();
    const {manager,subject}=memoryJournalKeys(admission,session);
    this.reserving.set(subject,(this.reserving.get(subject)??0)+1);
    this.blockSubject(subject);
    let confirmed:{blocked:boolean}|undefined;
    try{
      const intent=await this.request<{base:string;ids:string[];groups:string[];receipt:string|null;blocked:boolean}>(
        'beginRevoke',{group,manager});
      for(const revision of intent.groups){
        this.watching.get(revision)?.stop(true);
        this.watching.delete(revision);
      }
      if(intent.receipt){confirmed=intent;return;}
      const receipt=await revokeMemoryEvents(endpoint,admission,session,intent.ids,'r.'+intent.base);
      confirmed=await this.request<{blocked:boolean}>('finishRevoke',{base:intent.base,manager,receipt});
    }finally{
      const remaining=(this.reserving.get(subject)??1)-1;
      if(remaining)this.reserving.set(subject,remaining);else this.reserving.delete(subject);
      if(confirmed)this.adjust(subject,confirmed.blocked);
    }
  }

  /** A change of partition cannot reuse any source or append to a closed turn.
   * Check the new input before making the old source permanently unavailable. */
  async replace(endpoint:ProfileEndpoint,admission:ProductAdmission,session:MemorySession,group:string,input:Input){
    if(!session.access.write||input.sourceRevision!==1)throw new MemoryUnavailable();
    const replacement={...input,sourceId:'replacement.'+digest(group),turnId:'correction.'+digest(group)};
    const parts=prepareMemoryInput(replacement);
    await this.revoke(endpoint,admission,session,group);
    return this.persist(admission,session,replacement,parts,group);
  }

  /** Full packets remain fenced by every unfinished group, across all calls. */
  readLease(admission:ProductAdmission,session:MemorySession):ReadLease {
    return this.acquire(admission,session,false);
  }

  /** Keep the narrow lease private: it must never authorize history or general records. */
  async preferences(endpoint:ProfileEndpoint,admission:ProductAdmission,session:MemorySession,
    callId:string,turnId:number,signal:AbortSignal,mode:'address'|'context'){
    const lease=this.acquire(admission,session,mode==='address');
    const combined=AbortSignal.any([signal,lease.signal]);
    const dispose=()=>{signal.removeEventListener('abort',lease.dispose);lease.dispose();};
    signal.addEventListener('abort',lease.dispose,{once:true});
    try{
      combined.throwIfAborted();
      const data=await readPairPreferences(endpoint,admission,session,callId,turnId,combined,mode);
      const current=()=>!combined.aborted&&lease.current()&&Date.now()<data.until;
      if(!current())throw new MemoryUnavailable();
      return {address:data.address,current,dispose};
    }catch(error){dispose();throw error;}
  }

  private acquire(admission:ProductAdmission,session:MemorySession,addressOnly:boolean):ReadLease {
    const keys=memoryJournalKeys(admission,session);
    const registry=addressOnly?this.addressReaders:this.readers;
    const fenced=()=>addressOnly?this.addressBlocked.has(keys.subject):
      this.blocked.has(keys.subject)||this.reserving.has(keys.subject);
    if(this.failed||this.closed||!session.access.read||fenced())
      throw new MemoryUnavailable();
    const controller=new AbortController();
    const readers=registry.get(keys.subject)??new Set<AbortController>();readers.add(controller);registry.set(keys.subject,readers);
    let disposed=false;
    const dispose=()=>{
      if(disposed)return;disposed=true;controller.abort();readers.delete(controller);
      if(!readers.size&&registry.get(keys.subject)===readers)registry.delete(keys.subject);
      admission.signal.removeEventListener('abort',dispose);clearTimeout(timer);
    };
    const timer=setTimeout(dispose,Math.max(1,admission.scope.expiresAt-Date.now()));timer.unref();
    admission.signal.addEventListener('abort',dispose,{once:true});
    const current=()=>!disposed&&!controller.signal.aborted&&!this.failed&&!this.closed&&
      !fenced()&&this.stillAllowed(admission);
    if(!current()){dispose();throw new MemoryUnavailable();}
    return Object.freeze({signal:controller.signal,current,dispose});
  }

  /** Replays only persisted parts under the same verified product/contact grant. */
  async flush(endpoint:ProfileEndpoint,admission:ProductAdmission,session:MemorySession,group:string):Promise<void>{
    const keys=memoryJournalKeys(admission,session);
    if(!session.access.write||this.writing.has(keys.contact))throw new MemoryUnavailable();
    this.writing.add(keys.contact);
    try {
      const item=await this.request<Loaded>('load',{group,owner:keys.owner});
      const signal=this.watch(group,keys.owner,keys.subject,admission,item.deadline);
      for(const part of item.parts){
        if(item.receipts[part.index])continue;
        if(signal.aborted||!this.stillAllowed(admission))throw new MemoryUnavailable();
        const receipt=await appendMemoryPart(endpoint,admission,session,part,item.receipts,signal);
        if(signal.aborted||!this.stillAllowed(admission))throw new MemoryUnavailable();
        await this.request('receipt',{group,owner:keys.owner,index:part.index,value:receipt});
        item.receipts[part.index]=receipt;
      }
      if(signal.aborted||!this.stillAllowed(admission))throw new MemoryUnavailable();
      // A retry after a lost command receipt reuses the event refs and the same command key.
      const preference=item.parts.length===1&&'text' in item.parts[0]&&formalAddressRequest(item.parts[0].text)
        ?await rememberFormalAddress(endpoint,admission,session,group,item.receipts[0],signal):undefined;
      if(signal.aborted||!this.stillAllowed(admission))throw new MemoryUnavailable();
      const result=await this.request<{blocked:boolean}>('complete',{group,owner:keys.owner,preference});
      this.watching.get(group)?.stop();this.watching.delete(group);this.adjust(keys.subject,result.blocked,group);
    } catch {
      this.blockSubject(keys.subject);
      if(!this.stillAllowed(admission))await this.request('abandon',{group,owner:keys.owner}).catch(()=>{});
      throw new MemoryUnavailable();
    } finally {this.writing.delete(keys.contact);}
  }
  async pending(admission:ProductAdmission,session:MemorySession):Promise<readonly Pending[]>{
    const keys=memoryJournalKeys(admission,session);
    return this.request<Pending[]>('pending',{owner:keys.owner});
  }
  async status(admission:ProductAdmission,session:MemorySession,group:string):Promise<Readonly<{status:GroupStatus;receipts:number}>>{
    const keys=memoryJournalKeys(admission,session);
    const result=await this.request<{status:GroupStatus;receipts:number;blocked:boolean}>('status',{group,owner:keys.owner});
    this.adjust(keys.subject,result.blocked);
    return Object.freeze({status:result.status,receipts:result.receipts});
  }
  async close():Promise<void>{
    if(this.closed)return;
    for(const subject of this.readers.keys())this.invalidate(subject);
    for(const subject of this.addressReaders.keys())this.invalidate(subject,this.addressReaders);
    for(const watch of this.watching.values())watch.stop(true);this.watching.clear();
    try {await this.request('close',{});} finally {this.closed=true;await this.worker.terminate();}
  }
}
