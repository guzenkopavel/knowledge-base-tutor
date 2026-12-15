import { randomUUID } from 'node:crypto';
import type { Config } from '../config.ts';

export const TTS_BUDGET_LIMITS=Object.freeze({maxConcurrent:1,maxQueued:12,usefulWaitMs:1500,prefetchWaitMs:500});
type Request={group:string;owner:string;kind:'useful'|'prefetch';signal:AbortSignal;maxConcurrent?:number};
type Lease={signal:AbortSignal;release:()=>void};
type Job=Request&{resolve:(lease:Lease)=>void;reject:(reason:unknown)=>void;cleanup:()=>void};
type Group={active:Map<Job,AbortController>;queue:Job[];served:Map<string,number>;sequence:number};
export class TtsBudgetError extends Error {
  constructor(readonly code:'queue_full'|'queue_timeout'|'prefetch_exists'|'configuration_conflict'){super('TTS quota '+code);this.name='TtsBudgetError';}
}
export function ttsBudgetLimits(config:Pick<Config,'TTS_PROVIDER'|'TTS_MAX_CONCURRENT'|'GROK_TTS_MAX_CONCURRENT'|'MISTRAL_TTS_MAX_CONCURRENT'>){
  const override = config.TTS_PROVIDER === 'grok' ? config.GROK_TTS_MAX_CONCURRENT
    : config.TTS_PROVIDER === 'mistral' ? config.MISTRAL_TTS_MAX_CONCURRENT : undefined;
  return {...TTS_BUDGET_LIMITS, maxConcurrent:override ?? config.TTS_MAX_CONCURRENT};
}
export function quotaGroup(url:string,account?:string){
  // An explicit non-secret account/route label may join endpoints. Keys never enter identity or logs.
  return account?'account:'+account:'endpoint:'+new URL(url).origin;
}
export class TtsBudget {
  private groups=new Map<string,Group>();
  private capacities=new Map<string,number>();
  private limits:typeof TTS_BUDGET_LIMITS;
  constructor(limits:Partial<typeof TTS_BUDGET_LIMITS>={}){this.limits=Object.freeze({...TTS_BUDGET_LIMITS,...limits});}
  state(group:string){const value=this.groups.get(group);return {running:value?.active.size??0,queued:value?.queue.length??0};}
  acquire(request:Request):Promise<Lease>{
    if(request.signal.aborted)return Promise.reject(request.signal.reason);
    const capacity=request.maxConcurrent??this.capacities.get(request.group)??this.limits.maxConcurrent;
    if(!Number.isInteger(capacity)||capacity<1||capacity>32||
      (this.capacities.has(request.group)&&this.capacities.get(request.group)!==capacity))return Promise.reject(new TtsBudgetError('configuration_conflict'));
    this.capacities.set(request.group,capacity);
    let group=this.groups.get(request.group);
    if(!group){group={active:new Map(),queue:[],served:new Map(),sequence:0};this.groups.set(request.group,group);}
    if(group.queue.length>=this.limits.maxQueued)return Promise.reject(new TtsBudgetError('queue_full'));
    if(request.kind==='prefetch'&&group.queue.some(j=>j.owner===request.owner&&j.kind==='prefetch'))return Promise.reject(new TtsBudgetError('prefetch_exists'));
    const state=group;
    // New owners may join the current round, but cannot forever jump ahead of older waiting work.
    if(!state.served.has(request.owner))state.served.set(request.owner,state.sequence*2-1);
    return new Promise<Lease>((resolve,reject)=>{
      const remove=(reason:unknown)=>{
        const index=state.queue.indexOf(job);if(index<0)return;
        state.queue.splice(index,1);job.cleanup();reject(reason);this.drain(request.group,state);
      };
      const abort=()=>remove(request.signal.reason);
      const timer=setTimeout(()=>remove(new TtsBudgetError('queue_timeout')),
        request.kind==='prefetch'?this.limits.prefetchWaitMs:this.limits.usefulWaitMs);
      const job:Job={...request,resolve,reject,cleanup:()=>{clearTimeout(timer);request.signal.removeEventListener('abort',abort);}};
      state.queue.push(job);request.signal.addEventListener('abort',abort,{once:true});
      if(request.signal.aborted)abort();else this.drain(request.group,state);
    });
  }
  private drain(name:string,group:Group){
    while(group.active.size<(this.capacities.get(name)??this.limits.maxConcurrent)&&group.queue.length){
      const useful=group.queue.filter(j=>j.kind==='useful');const candidates=useful.length?useful:group.queue;
      const job=candidates.reduce((best,next)=>(group.served.get(next.owner)??0)<(group.served.get(best.owner)??0)?next:best);
      group.queue.splice(group.queue.indexOf(job),1);job.cleanup();
      if(job.signal.aborted){job.reject(job.signal.reason);continue;}
      const controller=new AbortController();group.active.set(job,controller);group.served.set(job.owner,++group.sequence*2);
      let released=false;
      job.resolve({signal:AbortSignal.any([job.signal,controller.signal]),release:()=>{
        if(released)return;released=true;group.active.delete(job);this.drain(name,group);
      }});
    }
    const owners=new Set([...group.queue,...group.active.keys()].map(j=>j.owner));
    for(const owner of group.served.keys())if(!owners.has(owner))group.served.delete(owner);
    if(!group.active.size&&!group.queue.length)this.groups.delete(name);
  }
  stopOwner(owner:string){
    for(const [name,group] of this.groups){
      for(const job of [...group.queue])if(job.owner===owner){
        group.queue.splice(group.queue.indexOf(job),1);job.cleanup();job.reject(new DOMException('Owner stopped','AbortError'));
      }
      for(const [job,controller] of group.active)if(job.owner===owner)controller.abort(new DOMException('Owner stopped','AbortError'));
      this.drain(name,group);
    }
  }
}
export const sharedTtsBudget=new TtsBudget();
export function speechQuota(options:{url?:string;owner?:string;quota?:{group:string;kind?:'useful'|'prefetch';maxConcurrent?:number}}){
  return {group:options.quota?.group??quotaGroup(options.url??'https://unknown-adapter.invalid'),owner:options.owner??randomUUID(),
    ...(options.quota?.maxConcurrent!==undefined&&{maxConcurrent:options.quota.maxConcurrent})};
}
