import {readCloudChatStream} from './cloud-chat-stream.ts';
import {CloudChatError,cloudProviderName} from './cloud-chat-error.ts';
import type {ChatMessage, ChatOptions, ToolCall} from './ollama.ts';

/** Both cloud providers use the OpenAI chat-completions response format. */
export class CloudChatClient {
 constructor(private readonly provider: 'OpenRouter'|'Chutes', private readonly key: string, readonly model: string,
  private readonly reasoning: 'none'|'omit'|'minimal'|'low' = 'none', private readonly upstream = '',
  private readonly fallbacks:readonly string[]=[],private readonly onProvider?:(provider:string)=>void) {}
 async chat(messages: ChatMessage[], tools: unknown[], signal: AbortSignal,
  onText: (chunk: string) => void = () => {}, options: ChatOptions = {}): Promise<ChatMessage> {
  const chutes = this.provider === 'Chutes';
  const stream = options.stream === true && tools.length === 0;
  const endpoint = chutes ? 'https://llm.chutes.ai/v1/chat/completions' : 'https://openrouter.ai/api/v1/chat/completions';
  const parameters = chutes ? {chat_template_kwargs:
   // This GLM template ignores enable_thinking and defaults to max reasoning.
   this.model === 'dealignai/GLM-5.3-Flash-UNCENSORED-TEE'
    ? {reasoning_effort:'low',clear_thinking:true} : {enable_thinking:false},
  } : {
   provider:this.upstream&&this.fallbacks.length?
    {require_parameters:true,order:[this.upstream,...this.fallbacks],only:[this.upstream,...this.fallbacks],allow_fallbacks:true}:
    {sort:'latency',require_parameters:true,...(this.upstream?{only:[this.upstream]}:{})},
   ...(this.reasoning==='omit'?{}:{reasoning:this.reasoning==='none'?{enabled:false}:{effort:this.reasoning}}),
  };
  const response = await fetch(endpoint, {
   method: 'POST', signal,
   headers: {'Content-Type':'application/json', Authorization:`Bearer ${this.key}`},
   body: JSON.stringify({model:this.model, messages, ...(tools.length ? {tools} : {}),
    stream, ...parameters, temperature:options.temperature ?? 0.3, max_tokens:options.maxOutputTokens??(this.reasoning==='low'||this.reasoning==='minimal'?1500:500)}),
  });
  if (signal.aborted) {await response.body?.cancel();signal.throwIfAborted();}
  options.onHeaders?.(response.status);
  const onProvider=options.onProvider??this.onProvider;
  if (!response.ok) {
   throw await CloudChatError.response(response,signal);
  }
  if (stream) return readCloudChatStream(response, signal, onText,onProvider);
  const data = await response.json() as any;
  signal.throwIfAborted();
  const choice = data.choices?.[0], message = choice?.message;
  if (data.error) throw CloudChatError.upstream(data.error.code,data.error.metadata);
  if(data.provider)onProvider?.(cloudProviderName(data.provider));
  if (!message || choice.finish_reason === 'length' || choice.finish_reason === 'error') {
   throw new CloudChatError('incomplete_response', choice?.finish_reason !== 'content_filter');
  }
  if (choice.finish_reason === 'content_filter') throw new CloudChatError('content_filter', false);
  const content = typeof message.content === 'string' ? message.content : '';
  let calls: ToolCall[];
  try {
   calls = (message.tool_calls ?? []).map((call: any) => {
    const fn = call.function;
    const args = JSON.parse(fn.arguments);
    if (typeof fn.name !== 'string' || !args || typeof args !== 'object' || Array.isArray(args)) throw new Error();
    return {function:{name:fn.name, arguments:args}};
   });
  } catch { throw new Error(`${this.provider}: invalid tool response`); }
  if (content) onText(content);
  return {role:'assistant',content,...(calls.length ? {tool_calls:calls} : {})};
 }
}
