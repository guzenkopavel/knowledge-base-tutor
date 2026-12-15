export type ChatOptions = {
  temperature?:number;maxOutputTokens?:number;stream?:boolean;
  onHeaders?:(status:number)=>void;
  onProvider?:(provider:string)=>void;
};
export type ChatMessage = { role: string; content: string; tool_calls?: ToolCall[]; tool_name?: string };
export type ToolCall = { function: { name: string; arguments: Record<string, unknown> } };

export async function* readNDJSON(stream: ReadableStream<Uint8Array>): AsyncGenerator<any> {
  const reader = stream.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  const parse = (line: string) => {
    const event = JSON.parse(line);
    if (event.error) throw new Error(String(event.error));
    return event;
  };
  try {
    while (true) {
      const { value, done } = await reader.read();
      buffer += done ? decoder.decode() : decoder.decode(value, { stream: true });
      let newline: number;
      while ((newline = buffer.indexOf('\n')) >= 0) {
        const line = buffer.slice(0, newline).trim(); buffer = buffer.slice(newline + 1);
        if (line) yield parse(line);
      }
      if (done) break;
      if (buffer.length > 1_000_000) throw new Error('Ollama: oversized stream event');
    }
    if (buffer.trim()) yield parse(buffer);
  } finally { await reader.cancel().catch(() => {}); reader.releaseLock(); }
}

export class OllamaClient {
  constructor(readonly baseUrl: string, readonly model: string) {}
  async chat(messages: ChatMessage[], tools: unknown[], signal: AbortSignal,
    onText: (chunk: string) => void = () => {}, options: ChatOptions = {}): Promise<ChatMessage> {
    const response = await fetch(`${this.baseUrl}/api/chat`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, signal,
      body: JSON.stringify({ model: this.model, messages, ...(tools.length ? { tools } : {}),
        stream: true, think: false, options: { temperature: options.temperature ?? 0.3, num_predict: options.maxOutputTokens ?? 500 } }),
    });
    if (!response.ok || !response.body) throw new Error(`Ollama: HTTP ${response.status}`);
    let content = ''; const calls: ToolCall[] = [];
    for await (const event of readNDJSON(response.body)) {
      signal.throwIfAborted();
      if (event.message?.content) { content += event.message.content; onText(event.message.content); }
      if (event.message?.tool_calls) calls.push(...event.message.tool_calls);
    }
    return { role: 'assistant', content, ...(calls.length ? { tool_calls: calls } : {}) };
  }
}
