import { setTimeout as delay } from 'node:timers/promises';
import { SpeechGroups, type Turn } from '../turn.ts';
import type { Trace } from '../diagnostics.ts';
import type { ChatMessage, OllamaClient } from './ollama.ts';
import { CloudChatError } from './cloud-chat-error.ts';
import {VoiceDeliveryPrefix, VoiceFormatError, compactExpressionPrompt, voiceDeliveryPrompt, voiceExpressionPrompt, type VoiceDelivery} from '../voice-delivery.ts';

export type VoiceReply = ChatMessage & {delivery?:VoiceDelivery};

export async function cloudReply(client: Pick<OllamaClient,'chat'>, messages: ChatMessage[], turn: Turn,
  budgetMs: number, trace: Trace, onGroup?: (group: string, delivery?:VoiceDelivery) => void, selectDelivery = false, maxAttempts=2, expression:boolean|'compact'=false): Promise<VoiceReply> {
  const started = performance.now();
  const deadline = started + budgetMs;
  const signal = AbortSignal.any([turn.signal, AbortSignal.timeout(budgetMs)]);
  const prompt=expression==='compact'?compactExpressionPrompt:expression?voiceExpressionPrompt:voiceDeliveryPrompt;
  const requestMessages = !selectDelivery ? messages : messages[0]?.role==='system'
    ? [{...messages[0],content:messages[0].content+'\n'+prompt},...messages.slice(1)]
    : [{role:'system',content:prompt},...messages];
  const bytes=Buffer.byteLength(JSON.stringify(requestMessages));
  if(expression)trace('llm.context',{turnId:turn.id,bytes,estimatedTokens:Math.ceil(bytes/4),count:requestMessages.length});
  for (let attempt = 1; ; attempt++) {
    const groups = onGroup && new SpeechGroups();
    const prefix = selectDelivery && groups ? new VoiceDeliveryPrefix() : undefined;
    let committed = false;
    let firstDelta = true;
    let firstContent = true;
    let reading = true;
    const emit = (text: string) => {
      if(groups && firstContent && text.trim()){
        firstContent=false;
        trace('llm.first_content',{turnId:turn.id,attempt,latencyMs:Math.round(performance.now()-started)});
      }
      if(groups && onGroup)for(const group of groups.push(text)){
        committed=true;
        onGroup(group,prefix?.delivery);
      }
    };
    try {
      signal.throwIfAborted();
      // Committed turn IDs start at 1. Drafts use the negated STT utterance ID, which can be zero.
      trace('llm.request', {turnId: turn.id, attempt, status: turn.id <= 0 ? 'draft' : 'main'});
      const answer = await client.chat(requestMessages, [], signal, delta => {
        if (!reading) return;
        signal.throwIfAborted();
        if(groups && firstDelta && delta.trim()){
          firstDelta=false;
          trace('llm.first_delta',{turnId:turn.id,attempt,latencyMs:Math.round(performance.now()-started)});
        }
        emit(prefix ? prefix.push(delta) : delta);
      }, {
        stream:Boolean(groups),
        onHeaders:status=>trace('llm.headers',{turnId:turn.id,attempt,status}),
        onProvider:provider=>trace('llm.provider',{turnId:turn.id,attempt,provider}),
      });
      signal.throwIfAborted();
      const complete = selectDelivery ? new VoiceDeliveryPrefix() : undefined;
      const content = complete ? (complete.push(answer.content)+complete.finish()).trim() : answer.content;
      if (!content.trim()) throw new CloudChatError('empty_response', true);
      if (groups && onGroup) {
        if(prefix)emit(prefix.finish());
        for (const group of groups.finish()) {
          committed = true;
          onGroup(group,prefix?.delivery);
        }
        if (!committed) throw new CloudChatError('empty_stream', true);
      }
      return {...answer,content,...(complete?{delivery:complete.delivery}:{})};
    } catch (error) {
      reading = false;
      signal.throwIfAborted();
      const failure = error instanceof CloudChatError ? error : error instanceof VoiceFormatError ? new CloudChatError('format_error',true)
        : error instanceof SyntaxError ? new CloudChatError('invalid_json', true)
        : error instanceof TypeError && (error.cause || /fetch failed|terminated/i.test(error.message))
          ? new CloudChatError('connection_error', true) : new CloudChatError('unknown', false);
      const waitMs = Math.max(200, failure.retryAfterMs);
      const retry = attempt < Math.min(2,maxAttempts) && !committed && failure.retryable && performance.now() + waitMs < deadline;
      const detail = {turnId:turn.id, attempt, reason:failure.reason,limitSource:failure.limitSource,
        provider:failure.provider,retryAfterMs:failure.retryAfterMs};
      trace('llm.failure', {...detail, status:committed ? 'after_first_group' : 'before_first_group'});
      if (!retry) throw error;
      trace('llm.retry', {...detail, delayMs:waitMs});
      await delay(waitMs, undefined, {signal});
    } finally {
      reading = false;
    }
  }
}
