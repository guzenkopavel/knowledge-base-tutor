import type { ChatMessage } from './ollama.ts';
import { CloudChatError,cloudProviderName } from './cloud-chat-error.ts';

/** OpenAI-compatible cloud chat completions use SSE. Only public assistant content can reach TTS. */
export async function readCloudChatStream(response: Response, signal: AbortSignal, onText: (chunk: string) => void,onProvider?:(provider:string)=>void): Promise<ChatMessage> {
  if (!response.body || !response.headers.get('content-type')?.startsWith('text/event-stream')) {
    await response.body?.cancel();
    throw new CloudChatError('invalid_stream', true);
  }
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = '', content = '', stopped = false,providerRecorded=false;
  const abort = () => { void reader.cancel().catch(() => {}); };
  signal.addEventListener('abort', abort, { once: true });
  try {
    while (true) {
      signal.throwIfAborted();
      const { value = '', done } = await reader.read();
      signal.throwIfAborted();
      buffer += value;
      // Multi-line data fields in one SSE event are joined with a newline.
      let boundary: RegExpExecArray | null;
      while ((boundary = /\r?\n\r?\n/.exec(buffer))) {
        const event = buffer.slice(0, boundary.index);
        buffer = buffer.slice(boundary.index + boundary[0].length);
        const data = event.split(/\r?\n/).filter(line => line.startsWith('data:'))
          .map(line => line.slice(5).trimStart()).join('\n');
        if (!data) continue;
        if (data === '[DONE]') {
          if (!stopped) throw new CloudChatError('incomplete_stream', true);
          return { role: 'assistant', content };
        }
        const payload = JSON.parse(data);
        const choice = payload.choices?.[0];
        if (payload.error) throw CloudChatError.upstream(payload.error.code,payload.error.metadata);
        if(payload.provider&&!providerRecorded){providerRecorded=true;onProvider?.(cloudProviderName(payload.provider));}
        if (choice?.finish_reason && choice.finish_reason !== 'stop') {
          throw new CloudChatError('incomplete_response', ['error','length'].includes(choice.finish_reason));
        }
        const text = choice?.delta?.content;
        if (typeof text === 'string' && text.length > 0) {
          if (stopped) throw new CloudChatError('invalid_stream', true);
          content += text;
          onText(text);
        }
        if (choice?.finish_reason === 'stop') stopped = true;
      }
      if (done || buffer.length > 1_000_000) throw new CloudChatError('incomplete_stream', true);
    }
  } finally {
    signal.removeEventListener('abort', abort);
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}
