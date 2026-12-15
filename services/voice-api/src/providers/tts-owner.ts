import { randomUUID } from 'node:crypto';
import { mkdir,open,readFile,readdir,rm,stat,writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';

const defaultDirectory=join(tmpdir(),'golos-tts-owners-v1');
type Owner={pid:number;kind:'api'|'offline';groups:string[]};
function alive(pid:number){try{process.kill(pid,0);return true;}catch(error){return (error as NodeJS.ErrnoException).code==='EPERM';}}
/** Local admission only. This file is NOT a distributed quota scheduler. */
export async function claimTtsOwner(owner:Omit<Owner,'pid'>,directory=defaultDirectory){
 if(!owner.groups.length||owner.groups.length>32)throw new Error('Invalid local TTS quota groups');
 await mkdir(directory,{recursive:true,mode:0o700});
 const lock=join(directory,'admission.lock'),deadline=performance.now()+2000;
 while(true){
  try{const handle=await open(lock,'wx',0o600);await handle.writeFile(String(process.pid));await handle.close();break;}
  catch(error){
   if((error as NodeJS.ErrnoException).code!=='EEXIST')throw error;
   try{const pid=Number(await readFile(lock,'utf8'));if((await stat(lock)).mtimeMs<Date.now()-30000&&(!Number.isInteger(pid)||pid<1||!alive(pid)))await rm(lock,{force:true});}catch{}
   if(performance.now()>deadline)throw new Error('TTS local admission busy; retry after the current launch finishes');
   await delay(20);
  }
 }
 const file=join(directory,process.pid+'-'+randomUUID()+'.json');
 try{
  const files=(await readdir(directory)).filter(f=>f.endsWith('.json'));
  if(files.length>500)throw new Error('TTS local owner registry overflow');
  for(const entry of files){
   const path=join(directory,entry);const content=await readFile(path,'utf8');
   if(content.length>12000)throw new Error('Invalid local TTS owner record');
   const record=JSON.parse(content) as Owner;
   if(!Number.isInteger(record.pid)||record.pid<1||!Array.isArray(record.groups))throw new Error('Invalid local TTS owner record');
   if(!alive(record.pid)){await rm(path,{force:true});continue;}
   if(record.groups.some(group=>owner.groups.includes(group)))throw new Error('Активен другой локальный API или генератор этой TTS-квоты. Остановите его перед запуском.');
  }
  await writeFile(file,JSON.stringify({...owner,pid:process.pid}),{flag:'wx',mode:0o600});
 }finally{await rm(lock,{force:true});}
 let released=false;
 return async()=>{if(!released){released=true;await rm(file,{force:true});}};
}
