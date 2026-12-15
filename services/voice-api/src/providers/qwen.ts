import WebSocket from 'ws';
import { randomUUID } from 'node:crypto';
import type { SpeechOptions } from './types.ts';
export type { SpeechOptions, SpeechChunk, SpeechSession } from './types.ts';
import { plainSpeechText } from '../voice-capabilities.ts';
import { sharedTtsBudget,speechQuota } from './tts-budget.ts';

export function qwenSessionConfig(voice: string, model: string,options:{instruction?:string;language?:string}={}): Record<string, any> {
  return { voice, mode:'commit', language_type:options.language==='ru'?'Russian':options.language==='en'?'English':'Auto', response_format:'pcm', sample_rate:24000,
    ...(model.includes('instruct') ? { instructions:options.instruction??'Speak naturally and calmly. Read only the supplied text, with short natural pauses and restrained intonation.', optimize_instructions:false } : {}) };
}

/** A WebSocket belongs to one assistant turn; abort closes it and discards all buffered work. */
export async function openSpeech(options: SpeechOptions) {
  options.signal.throwIfAborted();
  const url = new URL(options.url); url.searchParams.set('model', options.model);
  const lease=await sharedTtsBudget.acquire({...speechQuota(options),kind:options.quota?.kind??'useful',signal:options.signal});
  try{lease.signal.throwIfAborted();}catch(error){lease.release();throw error;}
  options={...options,signal:lease.signal};
  let ws:WebSocket;
  try{ws=new WebSocket(url,{headers:{Authorization:`Bearer ${options.key}`},handshakeTimeout:8000});}catch(error){lease.release();throw error;}
  let finished = false, ending = false, nextId = 0, active: {id:number;text:string}|undefined;
  const queue: {id:number;text:string}[] = [];
  let resolveReady:()=>void, rejectReady:(e:Error)=>void;
  const ready = new Promise<void>((resolve,reject)=>{resolveReady=resolve;rejectReady=reject;});
  let resolveDone:()=>void, rejectDone:(e:Error)=>void;
  const done = new Promise<void>((resolve,reject)=>{resolveDone=resolve;rejectDone=reject;});
  // The consumer may still be streaming LLM tokens when synthesis fails.
  void done.catch(()=>{});
  const send = (type:string,data:Record<string,unknown>={}) => {
    if (!finished && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({event_id:randomUUID(),type,...data}));
  };
  const cleanup = () => { clearTimeout(timer); options.signal.removeEventListener('abort',abort); if (ws.readyState === WebSocket.OPEN) ws.close(); else if (ws.readyState === WebSocket.CONNECTING) ws.terminate(); lease.release(); };
  const fail = (error:Error) => { if (finished) return; finished=true; cleanup(); rejectReady(error); rejectDone(error); };
  const abort = () => fail(new DOMException('Aborted','AbortError'));
  let timer:ReturnType<typeof setTimeout>;
  const arm=()=>{clearTimeout(timer);timer=setTimeout(()=>fail(new Error('Qwen: response timeout')),30000);};
  arm();
  let events=Promise.resolve();
  const next = () => {
    if (finished || active) return;
    active=queue.shift();
    if (active) { send('input_text_buffer.append',{text:plainSpeechText('alibaba',active.text)}); send('input_text_buffer.commit'); }
    else if (ending) send('session.finish');
  };
  options.signal.addEventListener('abort',abort,{once:true});
  ws.on('open',()=>send('session.update',{session:qwenSessionConfig(options.voice,options.model,options)}));
  ws.on('message',raw=>{
    if (finished) return;
    ws.pause();clearTimeout(timer);
    events=events.then(async()=>{
      if(finished)return;
      ws.pause();clearTimeout(timer);
      const event = JSON.parse(raw.toString());
      if (event.type === 'session.updated') resolveReady();
      if (event.type === 'error') fail(new Error(`Qwen: ${event.error?.code || 'synthesis error'}`));
      if (event.type === 'response.audio.delta' && active) await options.onAudio({pcm:event.delta,sampleRate:24000,segmentId:active.id,text:active.text});
      if (event.type === 'response.done') {
        if (event.response?.status === 'failed') { fail(new Error('Qwen: synthesis failed')); return; }
        if (active) options.onSegmentEnd(active.id,active.text);
        active=undefined; next();
      }
      if (event.type === 'session.finished') { finished=true; cleanup(); resolveDone(); }
    }).catch(()=>fail(new Error('Qwen: invalid stream event'))).finally(()=>{if(!finished){arm();ws.resume();}});
  });
  ws.on('error',()=>fail(new Error('Qwen: connection failed; check API key, region and balance')));
  ws.on('close',()=>{ if (!finished) fail(new Error('Qwen: connection closed before synthesis finished')); });
  await ready;
  return {
    append(text:string) { if (finished) throw new Error('Qwen speech is closed'); if (text.trim()) queue.push({id:nextId++,text:text.trim()}); next(); },
    finish() { ending=true; next(); return done; }, done,
    close:abort,
  };
}
