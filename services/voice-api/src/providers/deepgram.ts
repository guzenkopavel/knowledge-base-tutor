import WebSocket from 'ws';

export type SttEvent = { kind: 'start' | 'interim' | 'final' | 'error'; text: string };
export function deepgramUrl(model: string, sampleRate: number, terms: string[]): string {
  if (![8000,16000,24000,44100,48000].includes(sampleRate)) throw new Error('Unsupported microphone sample rate');
  const flux = model.startsWith('flux');
  const url = new URL(`wss://api.deepgram.com/${flux ? 'v2' : 'v1'}/listen`);
  url.searchParams.set('model', model); url.searchParams.set('encoding','linear16');
  url.searchParams.set('sample_rate', String(sampleRate));
  if (flux) {
    url.searchParams.set('language_hint','ru'); url.searchParams.set('eot_threshold','0.8');
    url.searchParams.set('eot_timeout_ms','4000');
  } else {
    url.searchParams.set('language','ru'); url.searchParams.set('interim_results','true');
    url.searchParams.set('vad_events','true'); url.searchParams.set('endpointing','800');
    url.searchParams.set('utterance_end_ms','1500');
    url.searchParams.set('punctuate','true');
  }
  for (const term of terms.slice(0,50)) url.searchParams.append('keyterm',term);
  return url.toString();
}
export function parseDeepgramEvent(event: any): SttEvent | null {
  if (event.type === 'Error') return {kind:'error',text:String(event.description || 'STT stream error')};
  if (event.type === 'SpeechStarted') return {kind:'start',text:''};
  if (event.type !== 'TurnInfo') return null;
  if (event.event === 'StartOfTurn' || event.event === 'TurnResumed') return {kind:'start',text:event.transcript || ''};
  return {kind:event.event === 'EndOfTurn' ? 'final' : 'interim',text:event.transcript || ''};
}

export async function connectDeepgram(options: {key:string;model:string;sampleRate:number;terms:string[];
  onEvent:(event:SttEvent)=>void; signal:AbortSignal; url?:string}) {
  options.signal.throwIfAborted();
  const ws = new WebSocket(options.url || deepgramUrl(options.model,options.sampleRate,options.terms), {
    headers:{Authorization:`Token ${options.key}`}, handshakeTimeout:8000,
  });
  let closed = false; let finals: string[] = [];
  const finishUtterance = () => {
    const text=finals.join(' ').trim(); finals=[];
    if(text)options.onEvent({kind:'final',text});
  };
  const close = () => { closed = true; if (ws.readyState === WebSocket.OPEN) ws.close(); else if (ws.readyState === WebSocket.CONNECTING) ws.terminate(); };
  const abort = () => close(); options.signal.addEventListener('abort',abort,{once:true});
  ws.on('message',raw => {
    if (closed) return;
    try {
      const event = JSON.parse(raw.toString());
      if (event.type === 'Results') {
        const text = event.channel?.alternatives?.[0]?.transcript || '';
        if (event.is_final && text) finals.push(text);
        if (event.speech_final) { finishUtterance(); }
        else if (text) options.onEvent({kind:'interim',text:[...finals, ...(event.is_final ? [] : [text])].join(' ')});
      } else if (event.type==='UtteranceEnd') {
        // Noise can prevent speech_final. Commit stable words at the word-gap
        // boundary; an empty buffer also deduplicates the two end signals.
        finishUtterance();
      } else { const parsed = parseDeepgramEvent(event); if (parsed) options.onEvent(parsed); }
    } catch { options.onEvent({kind:'error',text:'Неверный формат ответа распознавания.'}); }
  });
  ws.on('error',() => { if (!closed) options.onEvent({kind:'error',text:'Не удалось подключиться к Deepgram. Проверьте ключ и сеть.'}); });
  ws.on('close',() => { options.signal.removeEventListener('abort',abort); if (!closed) options.onEvent({kind:'error',text:'Соединение с распознаванием прервано.'}); });
  await new Promise<void>((resolve,reject) => {
    const aborted = () => { cleanup(); reject(new DOMException('Aborted','AbortError')); };
    const opened = () => { cleanup(); resolve(); };
    const failed = () => { cleanup(); reject(new Error('Deepgram connection failed')); };
    const cleanup = () => { ws.off('open',opened); ws.off('error',failed); ws.off('close',failed); options.signal.removeEventListener('abort',aborted); };
    ws.once('open',opened); ws.once('error',failed); ws.once('close',failed); options.signal.addEventListener('abort',aborted,{once:true});
  });
  return {sendAudio(data:Buffer) { if (!closed && ws.readyState === WebSocket.OPEN && ws.bufferedAmount < 512000) ws.send(data); },close};
}
