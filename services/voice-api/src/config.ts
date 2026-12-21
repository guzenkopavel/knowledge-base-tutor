import { defaultAssistantInstructions, defaultGreeting } from '@voice/voice-protocol/default-persona';
import { z } from 'zod';
import { isAbsolute, relative, resolve, sep } from 'node:path';
import type { VoiceBehaviorContext } from './voice-behavior.ts';
const schema = z.object({
  VOICE_CLIP_DIR:z.string().trim().min(1).optional(),
  VOICE_PROJECT_CONFIG:z.string().trim().min(1).optional(),
  VOICE_AUTH_MODE:z.enum(['demo','password']).default('demo'),
  VOICE_PERSONAL_MEMORY:z.enum(['0','1']).default('0'),
  VOICE_PERSONAL_STORIES:z.enum(['0','1']).default('0'),
  VOICE_PERSONAL_FOLLOWUP:z.enum(['0','1']).default('0'),
  VOICE_ACCOUNT_DIR:z.string().trim().default(''),
  VOICE_MEMORY_URL:z.string().trim().default(''),
  VOICE_MEMORY_PROVISION_TOKEN:z.string().default(''),
  VOICE_MEMORY_RUNTIME_TOKEN:z.string().default(''),
  VOICE_PROFILE_URL:z.string().trim().default(''),
  VOICE_PROFILE_PROVISION_TOKEN:z.string().default(''),
  VOICE_PROFILE_READ_TOKEN:z.string().default(''),
  VOICE_PROFILE_DICTIONARY_REVISION:z.coerce.number().int().nonnegative().safe().default(0),
  VOICE_MEMORY_JOURNAL_DIR:z.string().trim().default(''),
  VOICE_MEMORY_OUTPUT_AGENT:z.string().trim().default(''),
  VOICE_PERSONAL_TIMEZONE:z.string().trim().refine(value=>{
    try{new Intl.DateTimeFormat('en',{timeZone:value});return true;}catch{return false;}
  },'Нужен часовой пояс IANA.').default(Intl.DateTimeFormat().resolvedOptions().timeZone),
  VOICE_EXPRESSION_MODE:z.enum(['legacy','pilot']).default('legacy'),
  VOICE_ENGINE:z.enum(['legacy','pipecat']).default('pipecat'),
  PIPECAT_URL:z.string().regex(/^ws:\/\/127\.0\.0\.1:[1-9]\d{0,4}$/).url().default('ws://127.0.0.1:4371'),
  VOICE_INPUT_TOKEN:z.string().default(''),
  VOICE_ANALYSIS_ENABLED:z.enum(['0','1']).default('0'),
  VOICE_ANALYSIS_PORT:z.coerce.number().int().min(1024).max(65535).default(4388),
  VOICE_ALIGNER_MODEL:z.string().min(1).optional(),
  ASSISTANT_INSTRUCTIONS: z.string().trim().min(1).max(4000).default(defaultAssistantInstructions),
  ASSISTANT_GREETING: z.string().trim().min(1).max(500).default(defaultGreeting),
  PORT:z.coerce.number().int().min(1024).max(65535).default(4317),
  MAX_CONCURRENT_CALLS:z.coerce.number().int().min(1).max(8).default(3),
  VOICE_EARLY_REVIEW:z.enum(['off','shadow','active']).default('off'),
  VOICE_LIORA_RESPONSIVE:z.enum(['0','1']).default('0'),
  VOICE_JEV_BASELINE:z.string().optional(),
  VOICE_JEV_CONTEXT:z.enum(['0','1']).default('0'),
  VOICE_JEV_DELAYED_ACK:z.enum(['0','1']).default('0'),
  VOICE_JEV_TIMING:z.enum(['off','shadow','active']).default('off'),
  VOICE_FINAL_TIMEOUT_MS:z.coerce.number().int().min(1000).max(15000).default(6000),
  VOICE_VAD_PAUSE_MS:z.coerce.number().int().min(80).max(1000).default(180),
  BIND_HOST:z.enum(['127.0.0.1','0.0.0.0']).default('127.0.0.1'),
  PUBLIC_ORIGIN:z.union([z.literal(''),z.string().url().refine(v=>v.startsWith('https://')&&new URL(v).origin===v,'Expected exact HTTPS origin')]).default(''),
  LLM_PROVIDER:z.enum(['ollama','openrouter','chutes']).default('ollama'),
  GLM_VOICE_OUTPUT:z.enum(['whole','stream']).default('stream'),
  VOICE_PREEMPTIVE:z.enum(['off','llm','llm_tts']).default('off'),
  VOICE_EOU_MODE:z.enum(['smart','text_aware']).default('smart'),
  VOICE_TALKER_SOCIAL:z.enum(['0','1']).default('0'),
  VOICE_TALKER_MODE:z.enum(['off','pilot','openrouter']).default('off'),
  OPENROUTER_TALKER_MODEL:z.literal('qwen/qwen3.5-9b').optional(),
  CONVFILL_MODE:z.enum(['off','pilot','live']).default('off'),
  CHUTES_API_KEY:z.string().default(''),
  CHUTES_MODEL:z.string().default('dealignai/GLM-5.3-Flash-UNCENSORED-TEE'),
  OPENROUTER_LLM_REASONING:z.enum(['none','minimal','low']).default('none'),
  OPENROUTER_LLM_MODEL:z.string().default('google/gemma-4-31b-it'),
  OPENROUTER_LLM_PROVIDER:z.union([z.literal(''),z.string().regex(/^[a-z0-9-]+(?:\/[a-z0-9-]+)*$/)]).default(''),
  OPENROUTER_LLM_FALLBACK_PROVIDERS:z.union([
    z.string().max(512).transform(value=>value.trim()?value.split(',').map(p=>p.trim()):[]),z.array(z.string()),
  ]).pipe(z.array(z.string().regex(/^[a-z0-9-]+(?:\/[a-z0-9-]+)*$/)).max(4)).default([]),
  OLLAMA_URL:z.string().url().default('http://127.0.0.1:11434'),
  OLLAMA_MODEL:z.string().default('qwen3:1.7b'),
  DEEPGRAM_API_KEY:z.string().default(''),
  DEEPGRAM_MODEL:z.enum(['flux-general-multi','nova-3']).default('nova-3'),
  STT_PROVIDER:z.enum(['deepgram','yandex','vosk','whisper-mlx','grok']).default('deepgram'),
  XAI_API_KEY:z.string().default(''),
  GROK_STT_MODEL:z.literal('grok-voice-transcribe-2.0').default('grok-voice-transcribe-2.0'),
  WHISPER_MLX_MODEL:z.string().trim().min(1).default('mlx-community/whisper-large-v3-turbo'),
  STT_KEYTERMS:z.string().max(2000).default('').refine(text=>text.split(',').every(term=>term.trim().length<=100),'Термин STT_KEYTERMS не должен превышать 100 символов.'),
  YANDEX_STT_MODEL:z.enum(['general','general:rc','general:deprecated']).default('general'),
  TTS_PROVIDER:z.enum(['alibaba','openrouter','yandex','zonos','fish','grok','mistral']).default('alibaba'),
  TTS_QUOTA_GROUP:z.string().trim().max(160).regex(/^[a-zA-Z0-9._/-]*$/).default(''),
  TTS_MAX_CONCURRENT:z.coerce.number().int().min(1).max(32).default(1),
  GROK_TTS_MAX_CONCURRENT:z.coerce.number().int().min(1).max(32).optional(),
  GROK_TTS_VOICE:z.string().trim().min(1).max(128).default('carina'),
  GROK_TTS_LANGUAGE:z.enum(['auto','ru','en']).default('auto'),
  GROK_TTS_SPEED:z.coerce.number().min(0.7).max(1.5).default(1.05),
  GROK_TTS_FIRST_RETRY_MS:z.coerce.number().int().min(0).max(5000).refine(n=>n===0||n>=1000).default(0),
  GROK_TTS_LATENCY:z.coerce.number().int().min(0).max(2).default(1),
  MISTRAL_API_KEY:z.string().default(''),
  MISTRAL_TTS_LOOP_GUARD:z.enum(['0','1']).default('1'),
  MISTRAL_TTS_PRECONNECT_MS:z.coerce.number().int().min(2500).max(5000).default(2500),
  MISTRAL_TTS_PRECONNECT:z.enum(['0','1']).default('0'),
  MISTRAL_TTS_MAX_CONCURRENT:z.coerce.number().int().min(1).max(32).optional(),
  MISTRAL_TTS_VOICE:z.string().trim().min(1).max(128).default('voice_3132'),
  FISH_API_KEY:z.string().default(''),
  FISH_TTS_MODEL:z.enum(['s2.1-pro','s2.1-pro-free']).default('s2.1-pro'),
  FISH_VOICE_ID:z.union([z.literal(''),z.string().regex(/^[a-f\d]{32}$/i)]).default(''),
  YANDEX_API_KEY:z.string().default(''),
  ZONOS_VOICE:z.string().min(1).default('default_853b30a7338f306e'),
  YANDEX_TTS_MODEL:z.enum(['general','livetts']).default('livetts'),
  YANDEX_TTS_VOICE:z.string().default('vera'),
  YANDEX_TTS_ROLE:z.string().default('support'),
  OPENROUTER_API_KEY:z.string().default(''),
  JEV_MODE:z.enum(['off','shadow','active']).default('off'),
  WAITING_PHRASES_MODE:z.enum(['prepare','off']).default('prepare'),
  OPENROUTER_TTS_MODEL:z.string().default('x-ai/grok-voice-tts-1.0'),
  OPENROUTER_TTS_INSTRUCTION:z.string().optional(),
  OPENROUTER_TTS_VOICE:z.string().default('ara'),
  DASHSCOPE_API_KEY:z.string().default(''),
  QWEN_TTS_MODEL:z.string().default('qwen3-tts-instruct-flash-realtime'),
  QWEN_TTS_VOICE:z.string().default('Serena'),
  QWEN_TTS_URL:z.string().url().default('wss://dashscope-intl.aliyuncs.com/api-ws/v1/realtime'),
}).superRefine((config,ctx)=>{
  if(config.VOICE_PERSONAL_MEMORY==='1'&&config.VOICE_AUTH_MODE!=='password'){
    ctx.addIssue({code:'custom',path:['VOICE_PERSONAL_MEMORY'],message:'Личная память требует входа по паролю.'});
  }
  if(config.VOICE_PERSONAL_FOLLOWUP==='1'&&config.VOICE_PERSONAL_MEMORY!=='1'){
    ctx.addIssue({code:'custom',path:['VOICE_PERSONAL_FOLLOWUP'],message:'Вопросы о планах требуют личной памяти.'});
  }
  if(config.VOICE_AUTH_MODE==='password'&&!isAbsolute(config.VOICE_ACCOUNT_DIR)){
    ctx.addIssue({code:'custom',path:['VOICE_ACCOUNT_DIR'],message:'Для входа нужен абсолютный путь к отдельному каталогу аккаунтов.'});
  }
  if(config.VOICE_PERSONAL_MEMORY==='1'){
    const validEndpoint=(value:string)=>{
      try{
        const url=new URL(value),local=['127.0.0.1','localhost','[::1]'].includes(url.hostname);
        return (local?['http:','https:'].includes(url.protocol):url.protocol==='https:')&&
          !url.username&&!url.password&&!url.search&&!url.hash;
      }catch{return false;}
    };
    for(const key of ['VOICE_MEMORY_URL','VOICE_PROFILE_URL'] as const){
      if(!validEndpoint(config[key]))ctx.addIssue({code:'custom',path:[key],message:'Нужен адрес защищённой службы; HTTP разрешён только локально.'});
    }
    const tokens=['VOICE_MEMORY_PROVISION_TOKEN','VOICE_MEMORY_RUNTIME_TOKEN','VOICE_PROFILE_PROVISION_TOKEN','VOICE_PROFILE_READ_TOKEN'] as const;
    for(const key of tokens){
      if(!/^[\x21-\x7e]{16,4096}$/.test(config[key]))ctx.addIssue({code:'custom',path:[key],message:'Нужен отдельный ключ службы.'});
    }
    if(new Set(tokens.map(key=>config[key])).size!==tokens.length)
      ctx.addIssue({code:'custom',path:['VOICE_MEMORY_PROVISION_TOKEN'],message:'Для разных полномочий нужны отдельные ключи.'});
    const journal=config.VOICE_MEMORY_JOURNAL_DIR,accounts=config.VOICE_ACCOUNT_DIR;
    const contains=(parent:string,child:string)=>{
      const path=relative(resolve(parent),resolve(child));return path===''||(!path.startsWith('..'+sep)&&path!=='..'&&!isAbsolute(path));
    };
    if(!isAbsolute(journal)||!isAbsolute(accounts)||contains(journal,accounts)||contains(accounts,journal))
      ctx.addIssue({code:'custom',path:['VOICE_MEMORY_JOURNAL_DIR'],message:'Для журнала нужен отдельный абсолютный каталог.'});
    if(!/^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$/.test(config.VOICE_MEMORY_OUTPUT_AGENT))
      ctx.addIssue({code:'custom',path:['VOICE_MEMORY_OUTPUT_AGENT'],message:'Нужен идентификатор отправителя ответов.'});
    if(!config.VOICE_PROFILE_DICTIONARY_REVISION)
      ctx.addIssue({code:'custom',path:['VOICE_PROFILE_DICTIONARY_REVISION'],message:'Нужна проверенная версия словаря профиля.'});
  }
  if(config.VOICE_AUTH_MODE==='password'&&config.BIND_HOST!=='127.0.0.1'){
    ctx.addIssue({code:'custom',path:['BIND_HOST'],message:'Вход доступен только на локальном интерфейсе; для сети нужен защищённый прокси.'});
  }
  if(config.OPENROUTER_LLM_FALLBACK_PROVIDERS.length&&(!config.OPENROUTER_LLM_PROVIDER||
    new Set([config.OPENROUTER_LLM_PROVIDER,...config.OPENROUTER_LLM_FALLBACK_PROVIDERS]).size!==config.OPENROUTER_LLM_FALLBACK_PROVIDERS.length+1)){
    ctx.addIssue({code:'custom',path:['OPENROUTER_LLM_FALLBACK_PROVIDERS'],message:'Резерв требует основного провайдера и уникальных маршрутов.'});
  }
  if(config.STT_PROVIDER==='deepgram'&&config.VOICE_ENGINE==='pipecat'&&config.DEEPGRAM_MODEL!=='nova-3'){
    ctx.addIssue({code:'custom',path:['DEEPGRAM_MODEL'],message:'Pipecat с Deepgram использует Nova-3.'});
  }
  if(config.STT_PROVIDER!=='deepgram'&&config.VOICE_ENGINE!=='pipecat'){
    ctx.addIssue({code:'custom',path:['VOICE_ENGINE'],message:'Выбранный STT требует VOICE_ENGINE=pipecat.'});
  }
  if(config.STT_PROVIDER==='grok'&&config.STT_KEYTERMS.split(',').slice(0,50).some(term=>term.trim().length>50)){
    ctx.addIssue({code:'custom',path:['STT_KEYTERMS'],message:'Grok STT: термин не должен превышать 50 символов.'});
  }
  if(config.TTS_PROVIDER==='openrouter'&&config.OPENROUTER_TTS_MODEL==='x-ai/grok-voice-tts-1.0'&&!['ara','eve','rex','sal','leo'].includes(config.OPENROUTER_TTS_VOICE)){
    ctx.addIssue({code:'custom',path:['OPENROUTER_TTS_VOICE'],message:'Grok через OpenRouter: выберите голос ara, eve, rex, sal или leo.'});
  }
});
export type Config = z.infer<typeof schema> & {VOICE_BEHAVIOR?:VoiceBehaviorContext};
export function validateConfig(settings: Config): Config { return {...schema.parse(settings),...(settings.VOICE_BEHAVIOR&&{VOICE_BEHAVIOR:settings.VOICE_BEHAVIOR})}; }
export function readConfig(env:Record<string,string|undefined>=process.env):Config { return schema.parse(env); }
