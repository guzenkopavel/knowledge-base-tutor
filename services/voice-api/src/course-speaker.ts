import {spawn} from 'node:child_process';
import {resolve} from 'node:path';
import {createHash} from 'node:crypto';
import {readFileSync} from 'node:fs';

const trace=(reason:string,ms=0)=>{
  if(process.env.COURSE_VOICE_TIMINGS==='1')console.info('course speaker',reason,Math.round(ms),'ms');
};

export interface SpeakerGuard{
  capture(frame:Buffer):void;
  start():void;
  edge?():void;
  check():Promise<boolean>;
  discard():void;
  close():void;
}

// One anonymous reference per call, confined to an isolated helper process.
// No filesystem audio, identifiers, network endpoint or inherited service keys.
export function speakerFactory(model:string){
  const expected='98daf9bcf1c8abf3db374fec4c27a5eda7c58705bb3f180d057b085a72a88bb5';
  if(createHash('sha256').update(readFileSync(model)).digest('hex')!==expected)throw Error('Unexpected local speaker model');
  return (live=false):SpeakerGuard=>{
    const child=spawn(resolve('.venv/bin/python'),['-I',resolve('scripts/course-voice/speaker.py'),model,...(live?['live']:[])],{
      env:{OPENBLAS_NUM_THREADS:'1',OMP_NUM_THREADS:'1'},stdio:['pipe','pipe','ignore']});
    let dead=false,active=false,bytes=0,overflow=false;
    let frames:Buffer[]=[];
    let edge=0;
    const pending:((code:number)=>void)[]=[];
    const discard=()=>{edge=0;frames=[];active=false;overflow=false;bytes=0;};
    const close=()=>{
      if(dead)return;
      dead=true;discard();child.kill();
      pending.splice(0).forEach(done=>done(-1));
    };
    child.on('error',close).on('exit',close);
    child.stdin.on('error',close);
    child.stdout.on('data',(data:Buffer)=>{for(const byte of data)pending.shift()?.(byte);});
    return {
      capture(frame){
        if(dead||overflow)return;
        frames.push(frame);bytes+=frame.length;
        if(!active)while(bytes>48000)bytes-=frames.shift()!.length;
        if(bytes>48000*25){discard();overflow=true;}
      },
      start(){edge=0;active=true;},
      edge(){if(live&&active)edge=frames.length;},
      check(){
        if(dead||overflow||!active||!bytes||pending.length>=4){
          trace(dead?'closed':overflow?'overflow':pending.length>=4?'overloaded':'missing_audio');
          discard();return Promise.resolve(false);
        }
        // MLX may be decoding the first fragment while the learner resumes
        // speaking. Preserve that pre-roll for the next independent check.
        const tail=edge?frames.slice(edge):[];
        const size=Buffer.alloc(4);
        const data=Buffer.concat([size,...(edge?frames.slice(0,edge):frames)]);
        data.writeUInt32LE(data.length-4);
        discard();
        for(const frame of tail)this.capture(frame);
        return new Promise<boolean>(done=>{
          // One reference lives only in this call's worker. Scheduling a cold
          // worker on a busy host can take seconds. Wait without authorizing
          // any final text in the meantime. A timeout still fails closed.
          const started=performance.now();
          let expired=false;
          const timeout=setTimeout(()=>{expired=true;close();},12000);
          pending.push(code=>{
            clearTimeout(timeout);
            trace(expired?'timeout':code===49?'accepted':code===48?'speaker_change':
              code===50?'insufficient_audio':code===51?'model_error':'unavailable',performance.now()-started);
            done(code===49&&!expired);
          });
          child.stdin.write(data);
        });
      },
      discard,close,
    };
  };
}
