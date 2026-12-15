import { CloudChatClient } from './cloud-chat.ts';
import type { Config } from '../config.ts';
import type { ChatMessage } from './ollama.ts';

export const talkerModel = 'qwen3:1.7b';
const openRouterRoutes = {
  'qwen/qwen3.5-9b': { reasoning: 'none', upstream: 'primeintellect/fast' },
} as const;

export function createOpenRouterTalker(apiKey: string, model: NonNullable<Config['OPENROUTER_TALKER_MODEL']>) {
  const { reasoning, upstream } = openRouterRoutes[model];
  const client = new CloudChatClient('OpenRouter', apiKey, model, reasoning, upstream);
  return async (messages: ChatMessage[], signal: AbortSignal) =>
    (await client.chat(messages, [], signal, undefined, { stream: true, temperature: 0.2, maxOutputTokens: 48 })).content;
}

const keepAlive = '10m';
export function createTalker(baseUrl: string, request: typeof fetch = fetch) {
  return async (messages: ChatMessage[], signal: AbortSignal): Promise<string | undefined> => {
    const response = await request(new URL('/api/chat', baseUrl), {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, signal,
      body: JSON.stringify({
        model: talkerModel, messages, think: false, stream: false, keep_alive: keepAlive,
        options: { temperature: 0, num_ctx: 2048, num_predict: 40 },
      }),
    });
    if (!response.ok) throw new Error('Ollama Talker request failed');
    const data = await response.json();
    if (data.done !== true || data.done_reason === 'length') return;
    if (typeof data.message?.content === 'string') return data.message.content;
  };
}

export async function warmTalker(baseUrl: string) {
  const response = await fetch(new URL('/api/chat', baseUrl), {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, signal: AbortSignal.timeout(10000),
    body: JSON.stringify({ model: talkerModel, messages: [], stream: false, keep_alive: keepAlive, options: { num_ctx: 2048 } }),
  });
  await response.body?.cancel();
}
