import WebSocket from 'ws';
import type { SpeechOptions, SpeechSession } from './types.ts';
import { sharedTtsBudget, speechQuota } from './tts-budget.ts';
import { getVoiceCapabilities, plainSpeechText, renderNativeRecipe, resolveDelivery,resolvePace,mistralExpressiveness } from '../voice-capabilities.ts';

export const mistralTtsModel = 'voxtral-mini-tts-3-0';
export const mistralTtsUrl = 'wss://api.mistral.ai/v1/audio/speech/realtime';
const sampleRate = 24000;
const floatSampleBytes = 4;
export const mistralMaxCombinedTextChars = 300;

type Group = {id:number; text:string; count:number};
type ActiveGroup = Group & {sentAt:number; bytes:number; tail:Buffer};

export function mistralSpeechControls(options: SpeechOptions) {
  const capabilities = getVoiceCapabilities({provider:'mistral', model:options.model, voice:options.voice, language:options.language??'auto'});
  const delivery = options.delivery ?? resolveDelivery(capabilities, options.tone, options.behavior, options.conversationReply && !options.nativeRecipe && options.afterLaugh);
  const recipe = options.nativeRecipe ?? (delivery.recipeVersion === undefined ? undefined : {id:delivery.applied, version:delivery.recipeVersion});
  // Validate before acquiring quota; arbitrary recipes cannot set native controls.
  if (recipe) renderNativeRecipe(capabilities, recipe, '');
  const live = options.conversationReply && !options.nativeRecipe ? capabilities.realtimeReply : undefined;
  const conversation = live !== undefined;
  const policy = options.behavior?.policy;
  const useReplyStrength = conversation && delivery.reason !== 'policy' && policy?.register !== 'formal' &&
    (policy?.allowedTones.some(tone => tone !== 'neutral') ?? true);
  const expressiveness = conversation
    ? (useReplyStrength ? live.expressiveness : undefined)
    : mistralExpressiveness(recipe);
  const permitted=resolvePace(capabilities,options.pace,options.behavior);
  const pace=live && !live.paces.includes(permitted.applied)
    ? {...permitted,applied:'normal' as const,reason:'delivery'} : permitted;
  return {conversation, expressiveness, pace, render(text:string, quoteTags = false) {
    const tag = (name:string, value:string) => quoteTags ? `[${name}="${value}"]` : `[${name}=${value}]`;
    const rendered = recipe ? renderNativeRecipe(capabilities, recipe, text) : plainSpeechText('mistral', text);
    const paceTag = pace.applied === 'normal' ? '' : tag('pace', pace.applied);
    return rendered.replace(/^(?:\[emotion=([a-z]+)\])?/, (_prefix, emotion:string|undefined) =>
      (emotion ? tag('emotion', emotion) : '') + paceTag);
  }};
}

export async function openMistralSpeech(options: SpeechOptions, controls=mistralSpeechControls(options)): Promise<SpeechSession> {
  const url = new URL(options.url);
  url.searchParams.set('model', options.model);
  const {conversation, expressiveness, pace, render} = controls;
  const started = performance.now();
  const mode = options.quota?.kind ?? 'useful';
  const lease = await sharedTtsBudget.acquire({...speechQuota(options), kind:mode, signal:options.signal});
  let ws: WebSocket;
  try {
    lease.signal.throwIfAborted();
    ws = new WebSocket(url, {
      headers:{Authorization:`Bearer ${options.key}`}, handshakeTimeout:8000, maxPayload:1024 * 1024,
    });
  } catch (error) {
    lease.release();
    throw error;
  }

  let stopped = false;
  let ending = false;
  let configured = false;
  let nextId = 0;
  let active: ActiveGroup | undefined;
  const queue: Group[] = [];
  let dispatchTask: ReturnType<typeof setImmediate> | undefined;
  let resolveReady!: () => void;
  let rejectReady!: (error: Error) => void;
  const ready = new Promise<void>((resolve, reject) => { resolveReady = resolve; rejectReady = reject; });
  let resolveDone!: () => void;
  let rejectDone!: (error: Error) => void;
  const done = new Promise<void>((resolve, reject) => { resolveDone = resolve; rejectDone = reject; });
  void done.catch(() => {});

  let timer: ReturnType<typeof setTimeout>;
  const send = (payload: object) => ws.send(JSON.stringify(payload), error => {
    if (error) stop(new Error('Mistral: WebSocket send failed'));
  });
  const stop = (error?: Error) => {
    if (stopped) return;
    stopped = true;
    clearTimeout(timer);
    clearImmediate(dispatchTask);
    lease.signal.removeEventListener('abort', abort);
    queue.length = 0;
    active = undefined;
    // The final flush is acknowledged. Do not depend on a remote close handshake.
    if (ws.readyState !== WebSocket.CLOSED) ws.terminate();
    if (error) {
      rejectReady(error);
      rejectDone(error);
    } else resolveDone();
  };
  const abort = () => stop(new DOMException('Aborted', 'AbortError'));
  const arm = (ms: number) => {
    clearTimeout(timer);
    timer = setTimeout(() => stop(new Error('Mistral: response timeout')), ms);
  };
  const dispatch = () => {
    if (stopped || active) return;
    const group = queue.shift();
    if (!group) {
      if (ending) stop();
      return;
    }

    active = {...group, sentAt:performance.now(), bytes:0, tail:Buffer.alloc(0)};
    options.trace?.('tts.request', {segmentId:group.id, provider:'mistral', count:group.count});
    // Flush ends a generation; reapply all controls to each subsequent group.
    const text = render(group.text);
    options.trace?.('tts.mistral_controls',{segmentId:group.id,requestedPace:pace.requested,appliedPace:pace.applied,fallbackReason:pace.reason});
    send({type:'input_text.append', text});
    send({type:'input_text.flush'});
    arm(30000);
  };
  const scheduleDispatch = () => {
    if (!conversation || ending) {
      dispatch();
      return;
    }
    if (dispatchTask || active) return;
    // Merge text already delivered by the model while the socket was opening
    // or the previous generation was running. Never wait for more model text.
    dispatchTask = setImmediate(() => {
      dispatchTask = undefined;
      dispatch();
    });
  };
  const receive = async (value: string) => {
    const event = JSON.parse(value);
    switch (event.type) {
      case 'session.created':
        send({type:'session.update', session:{voice:options.voice, streaming_mode:'responsive', response_format:'pcm',
          ...(expressiveness !== undefined && {expressiveness})}});
        break;
      case 'session.updated':
        if (event.session?.voice !== options.voice || event.session?.response_format !== 'pcm' ||
            (expressiveness !== undefined && event.session?.expressiveness !== expressiveness))
          throw new Error('Mistral: unexpected speech configuration');
        options.trace?.('tts.mistral_session', {mode:'responsive', name:'expressiveness',
          value:event.session.expressiveness ?? 2});
        configured = true;
        clearTimeout(timer);
        resolveReady();
        break;
      case 'speech.audio.delta': {
        const group = active;
        if (!group || typeof event.audio_data !== 'string') throw new Error('Mistral: invalid audio event');
        const chunk = Buffer.from(event.audio_data, 'base64');
        if (!chunk.length || chunk.toString('base64').replace(/=+$/, '') !== event.audio_data.replace(/=+$/, ''))
          throw new Error('Mistral: invalid audio');
        const bytes = group.tail.length ? Buffer.concat([group.tail, chunk]) : chunk;
        const aligned = bytes.length - bytes.length % floatSampleBytes;
        group.tail = bytes.subarray(aligned);
        if (!aligned) break;
        // The realtime endpoint sends raw Float32 LE, while the voice transport uses PCM16 LE.
        const pcm = Buffer.allocUnsafe(aligned / 2);
        for (let offset = 0; offset < aligned; offset += floatSampleBytes) {
          const sample = bytes.readFloatLE(offset);
          if (!Number.isFinite(sample)) throw new Error('Mistral: non-finite audio sample');
          pcm.writeInt16LE(Math.round(Math.min(32767, Math.max(-32768, sample * 32768))), offset / 2);
        }
        if (!group.bytes) options.trace?.('tts.first_pcm', {
          segmentId:group.id, durationMs:Math.round(performance.now()-group.sentAt), sampleRate,
        });
        group.bytes += pcm.length;
        await options.onAudio({pcm:pcm.toString('base64'), sampleRate, segmentId:group.id, text:group.text});
        break;
      }
      case 'speech.audio.done': {
        const group = active;
        if (!group || !group.bytes || group.tail.length) throw new Error('Mistral: incomplete audio');
        clearTimeout(timer);
        active = undefined;
        options.trace?.('tts.segment_done', {
          segmentId:group.id, durationMs:Math.round(performance.now()-group.sentAt), bytes:group.bytes, sampleRate,
        });
        options.onSegmentEnd(group.id, group.text);
        scheduleDispatch();
        break;
      }
      case 'error':
        stop(new Error('Mistral: synthesis failed'));
        break;
    }
  };

  let events = Promise.resolve();
  ws.on('message', raw => {
    if (stopped) return;
    ws.pause();
    clearTimeout(timer);
    events = events.then(async () => {
      if (!stopped) await receive(raw.toString());
    }).catch(() => stop(new Error('Mistral: invalid audio stream')));
    const pending = events;
    void pending.then(() => {
      if (stopped || pending !== events) return;
      if (active) arm(30000);
      else if (!configured) arm(8000);
      ws.resume();
    });
  });
  ws.on('unexpected-response', (_request, response) => {
    response.resume();
    stop(new Error(`Mistral: HTTP ${response.statusCode}`));
  });
  ws.on('error', () => stop(new Error('Mistral: connection failed')));
  ws.on('close', code => {
    lease.release();
    if (stopped) return;
    options.trace?.('tts.mistral_close', {code, policyRejection:code === 4403});
    stop(new Error(code === 4403
      ? 'Mistral: synthesis rejected by provider policy'
      : 'Mistral: connection closed before synthesis finished'));
  });
  lease.signal.addEventListener('abort', abort, {once:true});
  if (lease.signal.aborted) abort();
  else arm(8000);
  options.trace?.('tts.budget', {segmentId:0, phase:'dispatch', mode, durationMs:Math.round(performance.now()-started)});
  await ready;
  return {
    append(text) {
      if (stopped || ending) throw new Error('Mistral speech is closed');
      const trimmed = text.trim();
      if (!trimmed) return;
      const last = queue.at(-1);
      if (conversation && last && last.text.length + 1 + trimmed.length <= mistralMaxCombinedTextChars) {
        last.text += ' ' + trimmed;
        last.count++;
      } else queue.push({id:nextId++, text:trimmed, count:1});
      scheduleDispatch();
    },
    finish() { ending = true; clearImmediate(dispatchTask); dispatch(); return done; },
    done,
    close:abort,
  };
}
