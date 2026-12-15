import type { ReadTurn } from './product-turn.ts';
import type { CallMemory } from './call-memory.ts';
import type { Config } from './config.ts';
import type { Trace } from './diagnostics.ts';
import type { RecordedPhrase } from './reaction-pack.ts';
import { createLlm } from './providers/llm.ts';
import type { OllamaClient } from './providers/ollama.ts';
import { connectDeepgram } from './providers/deepgram.ts';
import { connectPipecat } from './voice-input.ts';
import { alignPlayback } from './playback-alignment.ts';
import { WaitingPhrases } from './waiting-phrases.ts';
import { decideReaction } from './providers/jev.ts';
import { convfill, convfillOpening } from './providers/convfill.ts';
import { talkerEnabled } from './talker-reply.ts';
import { createOpenRouterTalker, createTalker } from './providers/talker.ts';
import type { ttsProvider } from './providers/tts.ts';
import type { openSpeech } from './providers/qwen.ts';

export type CallDependencies = {
  memory?: CallMemory;
  readTurn?: ReadTurn;
  activeCalls?: () => number;
  reactionPack?: RecordedPhrase[];
  /** Optional protected character gate; standalone calls do no extra work. */
  validateCharacter?: (signal:AbortSignal)=>Promise<void>;
  llm: Pick<OllamaClient, 'chat'>;
  stt: typeof connectDeepgram;
  speech: typeof openSpeech;
  voice: typeof connectPipecat;
  align: typeof alignPlayback;
  phrases: Pick<WaitingPhrases, 'get'>;
  decision: typeof decideReaction;
  talker: typeof convfill;
  opening: typeof convfillOpening;
  talkerReply: ReturnType<typeof createTalker>;
};

/** Compose the same providers for each product; overrides are supplied explicitly. */
export function createCallDependencies(config: Config, tts: ReturnType<typeof ttsProvider>, trace: Trace,
  overrides: Partial<CallDependencies> = {}): CallDependencies {
  const talkerReply = !talkerEnabled(config) ? async () => undefined
    : config.VOICE_TALKER_MODE === 'openrouter' && config.OPENROUTER_TALKER_MODEL
    ? createOpenRouterTalker(config.OPENROUTER_API_KEY, config.OPENROUTER_TALKER_MODEL)
    : createTalker(config.OLLAMA_URL);
  return { llm: createLlm(config, trace), stt: connectDeepgram, speech: tts.openSpeech, voice: connectPipecat,
    align: alignPlayback, phrases: new WaitingPhrases(), decision: decideReaction, talker: convfill,
    opening: convfillOpening, talkerReply, ...overrides };
}
