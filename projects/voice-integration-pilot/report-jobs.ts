// Local, synthetic report runner. Product and executor have distinct durable receipts.
// No background task holds an audio slot or a reference to a CallSession.
import {createHash,randomUUID} from 'node:crypto';
import {link,lstat,mkdir,open,readFile,unlink} from 'node:fs/promises';
import {join} from 'node:path';
import type {ProductScope} from '../../services/voice-api/src/product-access.ts';
import type {ProductCommand} from '../../services/voice-api/src/product-turn.ts';
import type {FinalInput} from '../../services/voice-api/src/call-memory.ts';

type Operation='start'|'status'|'cancel';
type Terminal='completed'|'cancelled'|'expired'|'rejected';
type State=Terminal|'accepted'|'running'|'cancelling'|'unknown';
type Intent={owner:string;key:string;until:number};
const digest=(items:string[])=>createHash('sha256').update(JSON.stringify(items)).digest('hex');
const messages:Record<State,string>={
  accepted:'Задание принято.',running:'Отчёт ещё готовится.',cancelling:'Запрошена отмена.',
  cancelled:'Задание отменено.',expired:'Срок задания истёк.',rejected:'Исполнитель отказал.',
  completed:'Отчёт готов. Проверка завершена.',unknown:'Состояние задания не подтверждено.',
};

// Write a complete immutable record before publishing it. The first terminal outcome wins.
async function read(path:string){
  try{return await readFile(path,'utf8');}
  catch(error){if((error as NodeJS.ErrnoException).code!=='ENOENT')throw error;return null;}
}
async function publish(directory:string,name:string,value:string,current:()=>boolean){
  const temp=join(directory,'.'+randomUUID());
  const file=await open(temp,'wx',0o600);
  try{
    await file.writeFile(value);await file.sync();
    if(!current())throw new Error('Access expired');
    try{await link(temp,join(directory,name));}
    catch(error){if((error as NodeJS.ErrnoException).code==='EEXIST')return false;throw error;}
    const folder=await open(directory,'r');
    try{await folder.sync();}finally{await folder.close();}
    return true;
  }finally{await file.close();await unlink(temp);}
}

function requireKey(key:string){
  if(!/^[a-f0-9]{64}$/.test(key))throw new Error('Invalid execution key');
}

export class TestReportExecutor {
  constructor(private readonly directory:string,private readonly now:()=>number=Date.now){}
  private async terminal(key:string){
    const value=await read(join(this.directory,key+'.done'));
    if(value!==null&&!['completed','rejected','cancelled','expired'].includes(value))throw new Error('Unknown outcome');
    return value as Terminal|null;
  }
  async start(intent:Intent,current:()=>boolean):Promise<State>{
    requireKey(intent.key);
    if(this.now()>=intent.until)return 'expired';
    const fresh=await publish(this.directory,intent.key+'.run',JSON.stringify(intent),current);
    return fresh?'accepted':this.status(intent.key);
  }
  async status(key:string):Promise<State>{
    requireKey(key);
    const outcome=await this.terminal(key);
    if(outcome)return outcome;
    const run=await read(join(this.directory,key+'.run'));
    if(!run)return 'unknown';
    if(this.now()>=JSON.parse(run).until)return this.finish(key,'expired');
    return await read(join(this.directory,key+'.cancel'))?'cancelling':'running';
  }
  async cancel(key:string,current:()=>boolean){
    const status=await this.status(key);
    if(status==='running')await publish(this.directory,key+'.cancel','requested',current);
    return this.status(key);
  }
  async finish(key:string,outcome:Terminal):Promise<Terminal>{
    requireKey(key);
    const run=await read(join(this.directory,key+'.run'));
    if(!run)throw new Error('Missing execution');
    if(this.now()>=JSON.parse(run).until)outcome='expired';
    if(outcome==='cancelled'&&!(await read(join(this.directory,key+'.cancel'))))throw new Error('No cancellation requested');
    await publish(this.directory,key+'.done',outcome,()=>true);
    return (await this.terminal(key))!;
  }
}

export async function reportStore(directory:string){
  await mkdir(directory,{mode:0o700,recursive:true});
  const dir=await lstat(directory);
  if(!dir.isDirectory()||dir.isSymbolicLink()||(dir.mode&0o077)!==0||
    (process.getuid&&dir.uid!==process.getuid()))throw new Error('Unsafe pilot storage');
  return directory;
}

/** The product resolves an independently confirmed intent ID, stable across retries.
 * The voice transcript by itself is insufficient to mint a job or select a recipient. */
export function reportCommands(directory:string,executor:TestReportExecutor,scope:ProductScope,characterId:string,
  confirm:(input:FinalInput,operation:Operation)=>{intentId:string;until:number}|null,
  now:()=>number=Date.now):ProductCommand{
  const owner=digest([scope.applicationId,scope.tenantId,scope.subjectId??'',scope.contactId,scope.channelId,
    scope.recipientId,characterId,...[...scope.audience].sort()]);
  return (input,text)=>{
    const operation=/^подтверждаю создание отч[её]та[.!]?$/iu.test(text)?'start':
      /^статус отч[её]та[.?]?$/iu.test(text)?'status':/^отмени отч[её]т[.!]?$/iu.test(text)?'cancel':null;
    if(!operation)return null;
    return {async run(current){
      if(!scope.actions.includes('generation')||!scope.subjectId||scope.audience.length!==1||
        scope.audience[0]!==scope.recipientId||!current())return 'Нет доступа к этому заданию.';
      const authorization=confirm(input,operation);
      if(!authorization||!/^[a-zA-Z0-9_-]{8,96}$/.test(authorization.intentId)||
        !Number.isSafeInteger(authorization.until))return 'Нет подтверждённого задания.';
      const {intentId,until}=authorization;
      const key=digest([scope.applicationId,scope.tenantId,intentId]);
      const row=key+'.intent';
      if(operation==='start'&&until>now()){
        await publish(directory,row,JSON.stringify({owner,key,until}),current);
      }
      const record=await read(join(directory,row));
      if(!current())throw new Error('Access expired');
      if(!record)return operation==='start'&&until<=now()?messages.expired:'Нет подтверждённого задания.';
      const saved=JSON.parse(record) as Intent;
      if(saved.owner!==owner||saved.key!==key||saved.until!==until)return 'Нет подтверждённого задания.';
      let status=await executor.status(key);
      if(!current())throw new Error('Access expired');
      if(operation==='start'&&status==='unknown')status=await executor.start(saved,current);
      if(operation==='cancel')status=await executor.cancel(key,current);
      if(!current())throw new Error('Access expired');
      return messages[status];
    }};
  };
}
