import type {Config} from '../config.ts';
import {OllamaClient} from './ollama.ts';
import {CloudChatClient} from './cloud-chat.ts';
import type {Trace} from '../diagnostics.ts';

export function isCloudLlm(config: Config) {return config.LLM_PROVIDER === 'chutes' || config.LLM_PROVIDER === 'openrouter';}

export function llmModel(config: Config) {
 switch (config.LLM_PROVIDER) {
  case 'chutes': return config.CHUTES_MODEL;
  case 'openrouter': return config.OPENROUTER_LLM_MODEL;
  case 'ollama': return config.OLLAMA_MODEL;
 }
}

export function llmConfigured(config: Config) {
 switch (config.LLM_PROVIDER) {
  case 'chutes': return Boolean(config.CHUTES_API_KEY);
  case 'openrouter': return Boolean(config.OPENROUTER_API_KEY);
  case 'ollama': return true;
 }
}

export function createLlm(config: Config,trace?:Trace): Pick<OllamaClient,'chat'> {
 switch (config.LLM_PROVIDER) {
  case 'chutes': return new CloudChatClient('Chutes', config.CHUTES_API_KEY, config.CHUTES_MODEL);
  case 'openrouter': return new CloudChatClient('OpenRouter', config.OPENROUTER_API_KEY, config.OPENROUTER_LLM_MODEL, config.OPENROUTER_LLM_REASONING,
    config.OPENROUTER_LLM_PROVIDER,config.OPENROUTER_LLM_FALLBACK_PROVIDERS,provider=>trace?.('llm.provider',{provider}));
  case 'ollama': return new OllamaClient(config.OLLAMA_URL, config.OLLAMA_MODEL);
 }
}

export async function llmReachable(config: Config) {
 if (!llmConfigured(config)) return false;
 const signal = AbortSignal.timeout(4000);
 try {
  if (config.LLM_PROVIDER === 'chutes') {
   const response = await fetch('https://llm.chutes.ai/v1/models', {signal});
   if (!response.ok) return false;
   const catalog = await response.json() as {data: {id:string}[]};
   return catalog.data.some(model => model.id === config.CHUTES_MODEL);
  }
  if (config.LLM_PROVIDER === 'openrouter') {
   return (await fetch('https://openrouter.ai/api/v1/key', {signal, headers:{Authorization:`Bearer ${config.OPENROUTER_API_KEY}`}})).ok;
  }
  return (await fetch(`${config.OLLAMA_URL}/api/version`, {signal})).ok;
 } catch { return false; }
}
