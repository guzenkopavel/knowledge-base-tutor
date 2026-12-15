/** Only bounded categories and HTTP status codes may enter the call journal. */
const limitSources=new Set(['openrouter_rate_limit','openrouter_account','openrouter_free','openrouter_ddos',
  'openrouter_in_flight_budget','openrouter_credits','openrouter_key_limit','openrouter_guardrail_budget','openrouter_workspace_budget',
  'upstream','upstream_pool','provider']);
const providers=new Set(['wafer','relace','chutes','fireworks','together','parasail','deepinfra','darkbloom','near-ai',
  'siliconflow','cohere','particle-ai','baseten','venice','z.ai','sail-research']);
export function cloudProviderName(value:unknown){
  const name=typeof value==='string'?value.toLowerCase().replaceAll(' ','-'):'';
  return providers.has(name)?name:'unknown';
}
function safeMetadata(value:unknown){
  const metadata=value&&typeof value==='object'?value as Record<string,unknown>:{};
  return {limitSource:typeof metadata.limit_source==='string'&&limitSources.has(metadata.limit_source)?metadata.limit_source:'unknown',
    provider:cloudProviderName(metadata.provider_name)};
}
export class CloudChatError extends Error {
  constructor(readonly reason: string, readonly retryable: boolean, readonly retryAfterMs = 0,
    readonly limitSource='unknown',readonly provider='unknown') {
    super('Cloud chat: ' + reason);
  }

  static http(status: number, retryAfter: string | null = null,metadata?:unknown) {
    const seconds = retryAfter && /^\d+$/.test(retryAfter) ? Number(retryAfter) : undefined;
    const wait = seconds !== undefined ? seconds * 1000 : Date.parse(retryAfter ?? '') - Date.now();
    const safe=safeMetadata(metadata);
    return new CloudChatError('http_' + status, [408, 425, 429, 500, 502, 503, 504].includes(status),
      Number.isFinite(wait) ? Math.max(0, wait) : 0,safe.limitSource,safe.provider);
  }

  static async response(response:Response,signal:AbortSignal){
    const reader=response.body?.getReader();let metadata:unknown;
    if(reader){
      const cancel=()=>{void reader.cancel().catch(()=>{});};
      const timer=setTimeout(cancel,300);signal.addEventListener('abort',cancel,{once:true});
      try{
        const parts:Uint8Array[]=[];let size=0;
        while(true){
          signal.throwIfAborted();const {value,done}=await reader.read();if(done)break;
          size+=value.byteLength;if(size>8192)break;parts.push(value);
        }
        if(size<=8192){const bytes=new Uint8Array(size);let offset=0;
          for(const part of parts){bytes.set(part,offset);offset+=part.byteLength;}
          metadata=JSON.parse(new TextDecoder().decode(bytes))?.error?.metadata;
        }
      }catch{signal.throwIfAborted();}
      finally{clearTimeout(timer);signal.removeEventListener('abort',cancel);await reader.cancel().catch(()=>{});reader.releaseLock();}
    }
    signal.throwIfAborted();return CloudChatError.http(response.status,response.headers.get('retry-after'),metadata);
  }

  static upstream(code: unknown,metadata?:unknown) {
    const status = Number(code);
    if (Number.isInteger(status) && status >= 400 && status < 600) return CloudChatError.http(status,null,metadata);
    return new CloudChatError('upstream_error', code == null || code === 'server_error');
  }
}
