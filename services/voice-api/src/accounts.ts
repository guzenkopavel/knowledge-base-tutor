import { createHash, randomBytes, randomUUID, scrypt, timingSafeEqual } from 'node:crypto';
import type { IncomingMessage } from 'node:http';
import { isAbsolute } from 'node:path';
import { Worker } from 'node:worker_threads';
import type { ProductAuthority, ProductLease } from './product-access.ts';

const ALGORITHM='scrypt-131072-8-1-v1';
const SESSION_MS=30*24*60*60*1000;
const IDLE_MS=7*24*60*60*1000;
const COOKIE='voice_session';
const digest=(token:string)=>createHash('sha256').update(token).digest('hex');
const makeToken=()=>randomBytes(32).toString('base64url');
const normalize=(value:string)=>value.trim().toLowerCase();
const validLogin=(value:string)=>/^[a-z0-9][a-z0-9._-]{2,63}$/.test(value);
const validPassword=(value:string)=>value.length>=12&&value.length<=128&&Buffer.byteLength(value,'utf8')<=256;

export class AccountError extends Error {
  constructor(readonly code:'invalid'|'credentials'|'taken'|'limited'|'unavailable') {super(code);}
}
type DbReply={type?:'ready'|'failed';id?:number;ok?:boolean;value?:unknown};
type DbAccount={id:string;login:string;salt:string;password_hash:string;algorithm:string};
type DbSession={id:string;login:string;expires:number;lastSeen:number};
type Current={controller:AbortController;expires:number;idleUntil:number;timer:ReturnType<typeof setTimeout>;accountId:string};
type Pending={resolve:(value:unknown)=>void;reject:()=>void;timer:ReturnType<typeof setTimeout>};

/** Server-side account authority, backed by an isolated single-process local store. */
export class Accounts implements ProductAuthority {
  private readonly worker:Worker;
  private readonly pending=new Map<number,Pending>();
  private readonly sessions=new Map<string,Current>();
  private readonly revoking=new Set<string>();
  private readonly changing=new Map<string,Set<{revoked:boolean}>>();
  private readonly attempts=new Map<string,{start:number;count:number}>();
  private next=0;private failed=false;private closed=false;private hashes=0;
  private readonly ready:Promise<void>;

  private constructor(directory:string,private readonly personas:string[],private readonly idleMs:number,
    private readonly lifetimeMs:number,private readonly manageMemory:boolean){
    this.worker=new Worker(new URL('./account-store-worker.mjs',import.meta.url),{workerData:{directory},execArgv:[]});
    this.ready=new Promise((resolve,reject)=>{
      const timer=setTimeout(()=>{this.fail();reject(new AccountError('unavailable'));},5000);timer.unref();
      this.worker.on('message',(message:DbReply)=>{
        if(message.type==='ready'){clearTimeout(timer);resolve();return;}
        if(message.type==='failed'){clearTimeout(timer);this.fail();reject(new AccountError('unavailable'));return;}
        if(message.id===undefined)return;
        const pending=this.pending.get(message.id);if(!pending)return;
        clearTimeout(pending.timer);this.pending.delete(message.id);
        if(message.ok)pending.resolve(message.value);else pending.reject();
      });
      this.worker.on('error',()=>{clearTimeout(timer);this.fail();reject(new AccountError('unavailable'));});
      this.worker.on('exit',()=>{clearTimeout(timer);if(!this.closed){this.fail();reject(new AccountError('unavailable'));}});
    });
  }
  static async open(directory:string,personas:string[],options:{idleMs?:number;lifetimeMs?:number;manageMemory?:boolean}={}):Promise<Accounts>{
    const idleMs=options.idleMs??IDLE_MS,lifetimeMs=options.lifetimeMs??SESSION_MS;
    if(!isAbsolute(directory)||personas.length<1||personas.length>64||new Set(personas).size!==personas.length||
      personas.some(id=>!id||id.length>128)||!Number.isSafeInteger(idleMs)||idleMs<50||!Number.isSafeInteger(lifetimeMs)||lifetimeMs<50)
      throw new AccountError('invalid');
    const accounts=new Accounts(directory,personas,idleMs,lifetimeMs,options.manageMemory===true);
    try{await accounts.ready;return accounts;}catch(error){await accounts.close();throw error;}
  }
  private fail(){
    if(this.failed)return;this.failed=true;
    for(const entries of this.changing.values())for(const item of entries)item.revoked=true;
    for(const entry of this.sessions.values()){clearTimeout(entry.timer);entry.controller.abort();}
    this.sessions.clear();
    for(const item of this.pending.values()){clearTimeout(item.timer);item.reject();}
    this.pending.clear();void this.worker.terminate();
  }
  private async request<T>(op:string,args:unknown):Promise<T>{
    await this.ready;
    if(this.failed||this.closed||this.pending.size>=256)throw new AccountError('unavailable');
    return new Promise<T>((resolve,reject)=>{
      const id=++this.next;
      const timer=setTimeout(()=>this.fail(),5000);timer.unref();
      this.pending.set(id,{resolve:value=>resolve(value as T),reject:()=>reject(new AccountError('unavailable')),timer});
      try{this.worker.postMessage({id,op,args});}catch{this.fail();}
    });
  }
  private limited(remote:string){
    const now=Date.now();
    for(const [key,value] of this.attempts)if(value.start+60_000<=now)this.attempts.delete(key);
    if(this.attempts.size>=4096&&!this.attempts.has(remote))throw new AccountError('limited');
    const item=this.attempts.get(remote)??{start:now,count:0};
    item.count++;this.attempts.set(remote,item);
    if(item.count>20)throw new AccountError('limited');
  }
  private async hash(password:string,salt:Buffer):Promise<Buffer>{
    if(this.hashes>=2)throw new AccountError('limited');
    this.hashes++;
    try{return await new Promise<Buffer>((resolve,reject)=>scrypt(password,salt,64,{N:131072,r:8,p:1,maxmem:160*1024*1024},
      (error,value)=>error?reject(new AccountError('unavailable')):resolve(value)));}
    finally{this.hashes--;}
  }
  private oldHash(request:IncomingMessage):string|undefined {
    const token=this.token(request);return token?digest(token):undefined;
  }
  private newSession(accountId:string,previousHash:string|undefined){
    const token=makeToken(),now=Date.now();
    return {token,tokenHash:digest(token),accountId,now,expires:now+this.lifetimeMs,previousHash};
  }
  private invalidate(tokenHash:string){
    for(const item of this.changing.get(tokenHash)??[])item.revoked=true;
    const entry=this.sessions.get(tokenHash);
    if(entry){clearTimeout(entry.timer);entry.controller.abort();this.sessions.delete(tokenHash);}
  }
  private changeGuard(tokenHash:string|undefined){
    if(!tokenHash)return {guard:{revoked:false},release:()=>{}};
    const guard={revoked:this.revoking.has(tokenHash)};
    const items=this.changing.get(tokenHash)??new Set<{revoked:boolean}>();
    items.add(guard);this.changing.set(tokenHash,items);
    return {guard,release:()=>{items.delete(guard);if(!items.size)this.changing.delete(tokenHash);}};
  }
  private remember(tokenHash:string,session:DbSession){
    const existing=this.sessions.get(tokenHash);
    if(existing&&(existing.accountId!==session.id||existing.controller.signal.aborted))this.invalidate(tokenHash);
    const item=this.sessions.get(tokenHash);
    if(item){clearTimeout(item.timer);item.idleUntil=session.lastSeen+this.idleMs;item.expires=session.expires;}
    const current=item??{controller:new AbortController(),expires:session.expires,idleUntil:session.lastSeen+this.idleMs,
      timer:undefined as unknown as ReturnType<typeof setTimeout>,accountId:session.id};
    this.sessions.set(tokenHash,current);
    const expire=()=>{
      if(this.sessions.get(tokenHash)!==current)return;
      const remaining=Math.min(current.expires,current.idleUntil)-Date.now();
      if(remaining<=0){this.invalidate(tokenHash);return;}
      current.timer=setTimeout(expire,Math.min(remaining,2_147_483_647));current.timer.unref();
    };
    expire();return current;
  }
  private token(request:IncomingMessage):string|undefined {
    const values=(request.headers.cookie??'').split(';').map(part=>part.trim()).filter(part=>part.startsWith(COOKIE+'='));
    if(values.length!==1)return;
    const value=values[0].slice(COOKIE.length+1);
    return /^[A-Za-z0-9_-]{43}$/.test(value)?value:undefined;
  }
  async register(login:string,password:string,request:IncomingMessage):Promise<{token:string;login:string}>{
    this.limited(request.socket.remoteAddress??'unknown');
    const name=normalize(login);
    if(!validLogin(name)||!validPassword(password))throw new AccountError('invalid');
    const previousHash=this.oldHash(request),{guard,release}=this.changeGuard(previousHash);
    try{
      const salt=randomBytes(16),hash=await this.hash(password,salt);
      if(guard.revoked)throw new AccountError('unavailable');
      const session=this.newSession(randomUUID(),previousHash),{token,...storedSession}=session;
      const created=await this.request<boolean>('register',{...storedSession,login:name,salt:salt.toString('base64'),
        passwordHash:hash.toString('base64'),algorithm:ALGORITHM});
      if(!created)throw new AccountError('taken');
      if(guard.revoked){await this.request('revoke',{tokenHash:session.tokenHash});throw new AccountError('unavailable');}
      if(previousHash)this.invalidate(previousHash);
      return {token,login:name};
    }finally{release();}
  }
  async login(login:string,password:string,request:IncomingMessage):Promise<{token:string;login:string}>{
    this.limited(request.socket.remoteAddress??'unknown');
    const name=normalize(login);
    if(!validLogin(name)||!validPassword(password))throw new AccountError('credentials');
    const previousHash=this.oldHash(request),{guard,release}=this.changeGuard(previousHash);
    try{
      const account=await this.request<DbAccount|null>('find',{login:name});
      // Unknown names still pay for one password hash, and receive the same answer.
      const salt=account?Buffer.from(account.salt,'base64'):Buffer.alloc(16);
      const expected=account?Buffer.from(account.password_hash,'base64'):Buffer.alloc(64);
      if(salt.length!==16||expected.length!==64||(account&&account.algorithm!==ALGORITHM))throw new AccountError('unavailable');
      const actual=await this.hash(password,salt);
      if(!timingSafeEqual(actual,expected)||!account)throw new AccountError('credentials');
      if(guard.revoked)throw new AccountError('unavailable');
      const session=this.newSession(account.id,previousHash),{token,...storedSession}=session;
      await this.request('login',storedSession);
      if(guard.revoked){await this.request('revoke',{tokenHash:session.tokenHash});throw new AccountError('unavailable');}
      if(previousHash)this.invalidate(previousHash);
      return {token,login:account.login};
    }finally{release();}
  }
  async status(request:IncomingMessage):Promise<{login:string;expiresAt:number}|null>{
    const resolved=await this.resolveSession(request);
    return resolved?{login:resolved.session.login,expiresAt:Math.min(resolved.current.expires,resolved.current.idleUntil)}:null;
  }
  private async resolveSession(request:IncomingMessage):Promise<{session:DbSession;tokenHash:string;current:Current}|null>{
    const token=this.token(request);if(!token||this.failed||this.closed)return null;
    const tokenHash=digest(token);if(this.revoking.has(tokenHash))return null;
    const session=await this.request<DbSession|null>('resolve',{tokenHash,now:Date.now(),idleMs:this.idleMs});
    if(!session||this.revoking.has(tokenHash)||this.failed){this.invalidate(tokenHash);return null;}
    const current=this.remember(tokenHash,session);return {session,tokenHash,current};
  }
  async resolve(request:IncomingMessage):Promise<ProductLease|null>{
    const resolved=await this.resolveSession(request);if(!resolved)return null;
    const {session,tokenHash,current}=resolved;
    const recipient='session.'+tokenHash;
    const active=()=>!this.failed&&!this.closed&&!this.revoking.has(tokenHash)&&!current.controller.signal.aborted&&
      Date.now()<current.expires&&Date.now()<current.idleUntil&&this.sessions.get(tokenHash)===current;
    return {signal:current.controller.signal,current:active,scope:{applicationId:'voice-web',tenantId:'default',
      recipientId:recipient,subjectId:session.id,contactId:session.id,channelId:'web',audience:[recipient],
      personaIds:this.personas,actions:this.manageMemory?['call','diagnostics','memory.manage']:['call','diagnostics'],
      revision:'session.'+tokenHash,expiresAt:session.expires}};
  }
  async logout(request:IncomingMessage):Promise<void>{
    const token=this.token(request);if(!token)return;
    const tokenHash=digest(token);this.revoking.add(tokenHash);this.invalidate(tokenHash);
    try{await this.request('revoke',{tokenHash});}finally{this.revoking.delete(tokenHash);}
  }
  cookie(token:string,secure:boolean){return `${COOKIE}=${token}; Path=/; HttpOnly; SameSite=Strict; Max-Age=${Math.floor(this.lifetimeMs/1000)}${secure?'; Secure':''}`;}
  clearCookie(secure:boolean){return `${COOKIE}=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0${secure?'; Secure':''}`;}
  async close(){
    if(this.closed)return;this.closed=true;
    for(const entries of this.changing.values())for(const item of entries)item.revoked=true;
    for(const item of this.sessions.values()){clearTimeout(item.timer);item.controller.abort();}this.sessions.clear();
    for(const item of this.pending.values()){clearTimeout(item.timer);item.reject();}this.pending.clear();
    await this.worker.terminate();
  }
}
