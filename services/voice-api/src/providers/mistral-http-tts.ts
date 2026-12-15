import { SpeechForbiddenError, type SpeechOptions } from './types.ts';
import { request } from 'node:https';
import { Readable } from 'node:stream';
import { guardedSpeech } from './guarded-speech.ts';
import { sharedTtsBudget, speechQuota } from './tts-budget.ts';
import { speechQueue } from './speech-queue.ts';
import { mistralMaxCombinedTextChars, type mistralSpeechControls } from './mistral-tts.ts';

const speechUrl = 'https://api.mistral.ai/v1/audio/speech';
const sampleRate = 24000;
const wavHeaderBytes = 44;
const maxEventChars = 1024 * 1024;

// Each turn owns at most one unsent request. No headers, credentials, text or
// quota lease until speechQueue dispatches the first real synthesis.
type SpeechResponse = Pick<Response,'status'|'ok'|'headers'|'body'>;
type Dispatch = (headers:Record<string,string>,body:string,signal:AbortSignal)=>Promise<SpeechResponse>;
const preparing = new WeakMap<AbortSignal, Dispatch>();
export type PreconnectStatus='cancelled'|'expired'|'failed'|'used';
export function prepareMistralSpeech(turn:AbortSignal, connect=()=>request(speechUrl,{method:'POST'}),
    ttlMs=2500,report?:(status:PreconnectStatus)=>void) {
  if(turn.aborted || preparing.has(turn))return;
  let pending:ReturnType<typeof request>;
  try { pending=connect(); } catch { report?.('failed');return; }
  let attached=true;
  const cancel=()=>finish('cancelled');
  const fail=()=>finish('failed');
  const timer=setTimeout(()=>finish('expired'),ttlMs);
  timer.unref();
  function finish(status:PreconnectStatus){
    if(!attached)return;
    attached=false;
    clearTimeout(timer);
    preparing.delete(turn);
    turn.removeEventListener('abort',cancel);
    pending.off('close',fail);
    // Keep an error handler for a late socket error after destroy.
    if(status==='used')pending.off('error',fail);
    else pending.destroy();
    report?.(status);
  }
  pending.once('close',fail);
  pending.once('error',fail);
  turn.addEventListener('abort',cancel,{once:true});
  preparing.set(turn,(headers,body,signal)=>{
    if(pending.destroyed||pending.socket?.destroyed){
      finish('failed');
      return fetch(speechUrl,{method:'POST',headers,body,signal});
    }
    finish('used');
    return new Promise<SpeechResponse>((resolve,reject)=>{
      const abort=()=>pending.destroy(signal.reason);
      signal.addEventListener('abort',abort,{once:true});
      pending.once('close',()=>signal.removeEventListener('abort',abort));
      pending.once('error',reject);
      pending.once('response',res=>{
        const status=res.statusCode??0;
        resolve({status,ok:status>=200&&status<300,
          body:Readable.toWeb(res) as NonNullable<Response['body']>,
          headers:new Headers({'content-type':res.headers['content-type']??''})});
      });
      try{
        for(const [name,value] of Object.entries(headers))pending.setHeader(name,value);
        pending.setHeader('content-length',Buffer.byteLength(body));
        pending.end(body);
      }catch(error){pending.destroy();reject(error);}
    });
  });
}

function validateWav(header:Buffer) {
  if (header.toString('ascii', 0, 4) !== 'RIFF' || header.toString('ascii', 8, 16) !== 'WAVEfmt ' ||
      header.readUInt32LE(16) !== 16 || header.readUInt16LE(20) !== 1 || header.readUInt16LE(22) !== 1 ||
      header.readUInt32LE(24) !== sampleRate || header.readUInt16LE(32) !== 2 ||
      header.readUInt16LE(34) !== 16 || header.toString('ascii', 36, 40) !== 'data') {
    throw new Error('Mistral: expected mono PCM16 WAV at 24000 Hz');
  }
}

export function openMistralHttpSpeech(options: SpeechOptions, {render, pace, expressiveness}:ReturnType<typeof mistralSpeechControls>) {
  // Keep the original route's quota identity so offline WebSocket work shares the same budget.
  let retried=false;
  const claimRetry=()=>{
    if(retried || sharedTtsBudget.state(speechQuota(options).group).queued)return false;
    retried=true;
    return true;
  };
  return speechQueue(options, async (text, segmentId, signal, onAudio, count) => {
    const headers={Authorization:`Bearer ${options.key}`, 'Content-Type':'application/json', Accept:'text/event-stream'};
    const body=JSON.stringify({model:options.model, voice_id:options.voice, input:render(text, true), stream:true,
      response_format:'wav', ...(expressiveness !== undefined && {expressiveness})});
    const read=async(signal:AbortSignal,emit:(pcm:Buffer)=>Promise<void>)=>{
      const started = performance.now();
      options.trace?.('tts.request', {segmentId, provider:'mistral', count});
      options.trace?.('tts.mistral_stream', {segmentId, mode:'http', name:'expressiveness',
        ...(expressiveness !== undefined && {value:expressiveness})});
      options.trace?.('tts.mistral_controls', {segmentId, requestedPace:pace.requested, appliedPace:pace.applied, fallbackReason:pace.reason});
      signal.throwIfAborted();
      const dispatch=segmentId===0 ? preparing.get(options.signal) : undefined;
      if(dispatch)options.trace?.('tts.prepared',{segmentId});
      const response = await (dispatch ? dispatch(headers,body,signal) : fetch(speechUrl,{method:'POST',signal,headers,body}));
      if (!response.ok) {
        const type=response.headers.get('content-type')?.split(';',1)[0].trim().toLowerCase();
        const mode=type==='application/json'?'json':type==='text/html'?'html':'other';
        options.trace?.('tts.headers',{segmentId,status:response.status,mode});
        await response.body?.cancel().catch(()=>{});
        if(response.status===403)throw new SpeechForbiddenError('Mistral: HTTP 403');
        throw new Error(`Mistral: HTTP ${response.status}`);
      }
      options.trace?.('tts.headers',{segmentId,status:response.status});
      let firstEvent=true;
      if (!response.body || !response.headers.get('content-type')?.startsWith('text/event-stream')) {
        await response.body?.cancel();
        throw new Error('Mistral: invalid audio stream');
      }

      const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
      const abort = () => { void reader.cancel().catch(() => {}); };
      signal.addEventListener('abort', abort, {once:true});
      let buffer = '', headerRead = false, tail = Buffer.alloc(0), bytes = 0;
      try {
        while (true) {
          signal.throwIfAborted();
          const {value = '', done} = await reader.read();
          signal.throwIfAborted();
          buffer += value;
          let boundary:RegExpExecArray|null;
          while ((boundary = /\r?\n\r?\n/.exec(buffer))) {
            if (boundary.index > maxEventChars) throw new Error('Mistral: oversized audio event');
            const event = buffer.slice(0, boundary.index);
            buffer = buffer.slice(boundary.index + boundary[0].length);
            const data = event.split(/\r?\n/).filter(line => line.startsWith('data:'))
              .map(line => line.slice(5).trimStart()).join('\n');
            if (!data) continue;
            const payload = JSON.parse(data);
            if(firstEvent){firstEvent=false;options.trace?.('tts.first_event',{segmentId});}
            if (payload?.type === 'speech.audio.done') {
              if (!bytes || tail.length) throw new Error('Mistral: incomplete audio');
              options.trace?.('tts.segment_done', {segmentId, durationMs:Math.round(performance.now()-started), bytes, sampleRate});
              return;
            }
            if (payload?.type !== 'speech.audio.delta' || typeof payload.audio_data !== 'string')
              throw new Error('Mistral: invalid audio event');
            const decoded = Buffer.from(payload.audio_data, 'base64');
            if (!decoded.length || decoded.toString('base64').replace(/=+$/, '') !== payload.audio_data.replace(/=+$/, ''))
              throw new Error('Mistral: invalid audio');
            let pcm = tail.length ? Buffer.concat([tail, decoded]) : decoded;
            if (!headerRead) {
              if (pcm.length < wavHeaderBytes) { tail = Buffer.from(pcm); continue; }
              validateWav(pcm);
              pcm = pcm.subarray(wavHeaderBytes);
              headerRead = true;
            }
            const aligned = pcm.length - pcm.length % 2;
            tail = Buffer.from(pcm.subarray(aligned));
            if (!aligned) continue;
            if (!bytes) options.trace?.('tts.first_pcm', {segmentId, durationMs:Math.round(performance.now()-started), sampleRate});
            bytes += aligned;
            await emit(pcm.subarray(0, aligned));
          }
          if (done || buffer.length > maxEventChars) throw new Error('Mistral: incomplete audio stream');
        }
      } finally {
        signal.removeEventListener('abort', abort);
        await reader.cancel().catch(() => {});
        reader.releaseLock();
      }
    };
    const emit=(pcm:Buffer)=>onAudio({pcm:pcm.toString('base64'),sampleRate,segmentId,text});
    if(!options.playoutRemainingMs)return read(signal,emit);
    await guardedSpeech({signal,segmentId,trace:options.trace,remainingMs:options.playoutRemainingMs,claimRetry},read,emit);
  }, false, mistralMaxCombinedTextChars, (id,text)=>options.onSegmentEnd(id,text));
}
