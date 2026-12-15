import type { StartMessage } from '@voice/voice-protocol';
import type { Config } from './config.ts';
import { isCloudLlm } from './providers/llm.ts';
import type { ttsProvider } from './providers/tts.ts';
import type { VoiceBehaviorContext } from './voice-behavior.ts';
import type { VoiceCapabilities } from './voice-capabilities.ts';
import { mainModelOnly, talkerEnabled } from './talker-reply.ts';

type TtsIdentity = Pick<ReturnType<typeof ttsProvider>, 'model' | 'voice' | 'capabilities'>;

export function requiresSpokenInterruption(config: Config, capabilities: VoiceCapabilities) {
  return config.STT_PROVIDER === 'grok' && capabilities.spokenInterruption === true;
}

/** Resolve the existing compatible voice path once, after the session's behavior is fixed. */
export function createVoiceRuntime(config: Config, tts: TtsIdentity, mode: StartMessage['mode'], behavior: VoiceBehaviorContext) {
  const expression = config.VOICE_EXPRESSION_MODE === 'pilot';
  const responsiveLiora = config.VOICE_LIORA_RESPONSIVE === '1' && expression && mode === 'voice' &&
    tts.voice === 'liora' && config.TTS_PROVIDER === 'grok' && behavior.policy.reactionMode === 'responsive' &&
    behavior.policy.preferShortAcks === true;
  const usesVoxtralDelivery = config.TTS_PROVIDER === 'mistral' && Boolean(tts.capabilities.toneRecipes.warm);
  const selectsDelivery = mode === 'voice' && isCloudLlm(config) &&
    (expression || usesVoxtralDelivery || config.TTS_PROVIDER === 'grok' ||
      (config.TTS_PROVIDER === 'openrouter' && tts.model === 'google/gemini-3.8-flash-lite-tts'));
  const glm = config.LLM_PROVIDER === 'openrouter' &&
    config.OPENROUTER_LLM_MODEL === 'z-ai/glm-5.3-flash';
  const replyFormat = responsiveLiora && glm ? 'compact' as const : expression;
  const cloudTalker = config.VOICE_TALKER_MODE === 'openrouter';
  const enabled=talkerEnabled(config);
  const socialTalker = cloudTalker && enabled && config.VOICE_TALKER_SOCIAL === '1';
  return Object.freeze({ expression, responsiveLiora, usesVoxtralDelivery, selectsDelivery, replyFormat,
    cloudTalker, socialTalker, talkerEnabled: enabled, glmOnly: glm && mainModelOnly(config),
    speechBehavior: expression || usesVoxtralDelivery ? behavior : undefined });
}

export type VoiceRuntime = ReturnType<typeof createVoiceRuntime>;
