import {execFile} from 'node:child_process';
import {mkdtemp, readFile, rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';

// macOS say needs a seekable file for the WAV header. Private temp directory,
// no user text in argv, process diagnostics or shared caches.
export async function courseLocal(text:string,voice:'auto'|'en'|'ru',signal:AbortSignal):Promise<Buffer>{
  signal.throwIfAborted();
  const dir=await mkdtemp(join(tmpdir(),'lesson-'));
  const path=join(dir,'out.wav');
  try{
    const russian=voice==='ru'||(voice==='auto'&&/\p{Script=Cyrillic}/u.test(text));
    await new Promise<void>((resolve,reject)=>{
      const child=execFile('/usr/bin/say',['-v',russian?'Milena':'Samantha','--file-format=WAVE',
        '--data-format=LEI16@24000','-o',path],{signal,timeout:20000,env:{PATH:'/usr/bin:/bin'}},
        error=>error?reject(new Error('Speech synthesis unavailable')):resolve());
      child.stdin?.on('error',()=>{}).end(text.replace(/[\[\]]/gu,' '));
    });
    signal.throwIfAborted();
    const data=await readFile(path,{signal});
    let ready=false;
    for(let offset=12;offset+8<=data.length;){
      const key=data.toString('ascii',offset,offset+4),length=data.readUInt32LE(offset+4);
      offset+=8;
      if(offset+length>data.length)break;
      if(key==='fmt '&&length>=16)ready=data.readUInt16LE(offset)===1&&data.readUInt16LE(offset+2)===1&&
        data.readUInt32LE(offset+4)===24000&&data.readUInt16LE(offset+14)===16;
      if(key==='data'&&ready&&length>0&&length%2===0)return data.subarray(offset,offset+length);
      offset+=length+(length%2);
    }
    throw new Error('Invalid speech PCM');
  }finally{await rm(dir,{recursive:true,force:true});}
}
