import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createHash } from 'node:crypto';
import { readPack, type ReactionPhrase } from './reaction-pack.ts';
import { z } from 'zod';
import { personaIdSchema, type PersonaCatalog } from '@voice/voice-protocol';
import { validateConfig, type Config } from './config.ts';
import { ttsProvider } from './providers/tts.ts';
import { createVoiceBehavior, voiceBehaviorSchema } from './voice-behavior.ts';

const value = z.string().trim().min(1);
const namedVoice = { voice: value };
const modelVoice = { ...namedVoice, model: value };
const voiceSchema = z.discriminatedUnion('provider', [
  z.strictObject({ provider:z.literal('grok'), ...namedVoice, language:z.enum(['auto','ru','en']).optional(),
    speed:z.number().min(0.7).max(1.5).optional(), latency:z.number().int().min(0).max(2).optional() }),
  z.strictObject({ provider: z.literal('mistral'), ...namedVoice }),
  z.strictObject({ provider: z.literal('openrouter'), ...modelVoice, instruction: value.optional() }),
  z.strictObject({ provider: z.literal('yandex'), ...namedVoice, model: z.enum(['general','livetts']), role: value.optional() }),
  z.strictObject({ provider: z.literal('alibaba'), ...modelVoice }),
  z.strictObject({ provider: z.literal('fish'), voice: z.string().regex(/^[a-f\d]{32}$/i), model: z.enum(['s2.1-pro','s2.1-pro-free']) }),
  z.strictObject({ provider: z.literal('zonos'), ...namedVoice }),
]);
const manifestSchema = z.strictObject({
  id: personaIdSchema,
  name: value,
  defaultPersonaId: personaIdSchema,
  voices: z.record(personaIdSchema, voiceSchema).default({}),
  personas: z.array(z.strictObject({
    id: personaIdSchema, name: value, description: value.optional(), voiceId: personaIdSchema.optional(), phrasePack: value.optional(),
    // This server-owned mapping is explicit; a shared voice or display name is not an identity.
    characterId: personaIdSchema.optional(),
    greeting: value.max(500).optional(), instructions: value.max(4000).optional(),
    voiceBehavior:voiceBehaviorSchema.optional(), expressionMode:z.enum(['legacy','pilot']).optional(),
  })).min(1),
});

function voiceSettings(preset: z.infer<typeof voiceSchema>): Partial<Config> {
  switch (preset.provider) {
    case 'grok': return { TTS_PROVIDER:preset.provider,GROK_TTS_VOICE:preset.voice,
      ...(preset.language && {GROK_TTS_LANGUAGE:preset.language}), ...(preset.speed!==undefined && {GROK_TTS_SPEED:preset.speed}),
      ...(preset.latency!==undefined && {GROK_TTS_LATENCY:preset.latency}) };
    case 'mistral': return { TTS_PROVIDER:preset.provider, MISTRAL_TTS_VOICE:preset.voice };
    case 'openrouter': return { TTS_PROVIDER: preset.provider, OPENROUTER_TTS_MODEL: preset.model, OPENROUTER_TTS_VOICE: preset.voice,
      ...(preset.instruction && { OPENROUTER_TTS_INSTRUCTION: preset.instruction }) };
    case 'yandex': return { TTS_PROVIDER: preset.provider, YANDEX_TTS_MODEL: preset.model, YANDEX_TTS_VOICE: preset.voice,
      ...(preset.role && { YANDEX_TTS_ROLE: preset.role }) };
    case 'fish': return { TTS_PROVIDER: preset.provider, FISH_TTS_MODEL: preset.model, FISH_VOICE_ID: preset.voice };
    case 'alibaba': return { TTS_PROVIDER: preset.provider, QWEN_TTS_MODEL: preset.model, QWEN_TTS_VOICE: preset.voice };
    case 'zonos': return { TTS_PROVIDER: preset.provider, ZONOS_VOICE: preset.voice };
  }
}

export function loadProject(base: Config) {
  const file = base.VOICE_PROJECT_CONFIG ?? new URL('../../../projects/base/project.json', import.meta.url);
  const manifest = manifestSchema.parse(JSON.parse(readFileSync(file, 'utf8')));
  const packs = new Map<string, ReactionPhrase[]>();
  const catalogs=new Map<string,ReactionPhrase[]>();
  const packFiles=new Map<string,string>();
  const directory = dirname(typeof file === 'string' ? resolve(file) : fileURLToPath(file));
  const configs = new Map<string, Config>();
  const characterIds = new Map<string, string>();
  const voices = new Map(Object.entries(manifest.voices).map(([id, preset]) =>
    [id, validateConfig({ ...base, ...voiceSettings(preset) })] as const));
  const catalog: PersonaCatalog = { projectId: manifest.id, name: manifest.name, defaultPersonaId: manifest.defaultPersonaId, personas: [] };
  for (const persona of manifest.personas) {
    if (configs.has(persona.id)) throw new Error('Повторяется personaId: ' + persona.id);
    if (persona.characterId) characterIds.set(persona.id, persona.characterId);
    const config = persona.voiceId ? voices.get(persona.voiceId) : base;
    if (!config) throw new Error('Неизвестный voiceId: ' + persona.voiceId);
    const tts = ttsProvider(config);
    if (persona.phrasePack) {
      const path=resolve(directory,persona.phrasePack);
      const catalog=catalogs.get(path)??readPack(path);
      catalogs.set(path,catalog);
      packFiles.set(persona.id,path);
      // Another voice's recording or review must not change this persona's behavior revision.
      packs.set(persona.id,catalog.map(phrase=>phrase.recordings ? {...phrase,
        recordings:phrase.recordings.filter(r=>r.provider===config.TTS_PROVIDER&&r.model===tts.model&&r.voice===tts.voice)
      } : phrase));
    }
    const instructions=persona.instructions??config.ASSISTANT_INSTRUCTIONS;
    const context=createVoiceBehavior({instructions,behavior:persona.voiceBehavior,
      voice:{provider:config.TTS_PROVIDER,model:tts.model,voice:tts.voice,language:config.TTS_PROVIDER==='grok'?config.GROK_TTS_LANGUAGE:'auto'},
      packId:persona.phrasePack?persona.phrasePack+':'+createHash('sha256').update(JSON.stringify(packs.get(persona.id))).digest('hex'):''});
    configs.set(persona.id, { ...config, ...(persona.phrasePack && { CONVFILL_MODE: 'off' as const }), ASSISTANT_INSTRUCTIONS:instructions,
      ASSISTANT_GREETING: persona.greeting ?? config.ASSISTANT_GREETING,VOICE_BEHAVIOR:context,VOICE_EXPRESSION_MODE:persona.expressionMode??config.VOICE_EXPRESSION_MODE });
    catalog.personas.push({ id: persona.id, name: persona.name, description: persona.description,
      voice: tts.voice, ttsConfigured: tts.configured });
  }
  const defaultConfig = configs.get(manifest.defaultPersonaId);
  if (!defaultConfig) throw new Error('Неизвестная личность по умолчанию: ' + manifest.defaultPersonaId);
  return { catalog, configs, defaultConfig, packs,packFiles, characterIds };
}
