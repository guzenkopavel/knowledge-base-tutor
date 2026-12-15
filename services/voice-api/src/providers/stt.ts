import type {Config} from '../config.ts';

export function sttKeyterms(config:Config){
 return config.STT_KEYTERMS.split(',').map(term=>term.trim()).filter(Boolean).slice(0,50);
}

export function sttProvider(config:Config){
 if (config.STT_PROVIDER === 'grok') return {name:'Grok',model:config.GROK_STT_MODEL,configured:Boolean(config.XAI_API_KEY)};
 if (config.STT_PROVIDER === 'whisper-mlx') return {name:'Whisper MLX',model:config.WHISPER_MLX_MODEL,configured:true};
 if (config.STT_PROVIDER === 'vosk') return {name:'Vosk',model:'vosk',configured:true};
 return config.STT_PROVIDER==='yandex'
  ? {name:'Yandex SpeechKit',configured:Boolean(config.YANDEX_API_KEY),model:config.YANDEX_STT_MODEL}
  : {name:'Deepgram',configured:Boolean(config.DEEPGRAM_API_KEY),model:config.DEEPGRAM_MODEL};
}
