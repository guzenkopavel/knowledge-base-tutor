import { z } from 'zod';
import { MAX_UTTERANCE_CHARS } from './input-limits';
export * from './input-limits';
import { diagnosticMessage } from './diagnostics';

export const callStateSchema = z.enum([
  'idle',
  'connecting',
  'listening',
  'processing',
  'speaking',
  'ended',
  'error',
]);

export const playbackAckSchema=z.object({type:z.literal('playback_control_ack'),turnId:z.number().int().nonnegative(),controlId:z.number().int().positive(),action:z.enum(['pause','resume']),queuedSamples:z.number().int().min(0).max(1440000)}).strict();
export type PlaybackAck=z.infer<typeof playbackAckSchema>;
export const playbackSourceSchema=z.discriminatedUnion('kind',[
 z.object({kind:z.literal('reply'),turnId:z.number().int().nonnegative(),segmentId:z.number().int().min(-1)}).strict(),
 z.object({kind:z.literal('listener'),utteranceId:z.number().int().positive(),playbackId:z.number().int().positive()}).strict(),
]);
export type PlaybackSource=z.infer<typeof playbackSourceSchema>;
export const playbackCursorSchema=z.object({type:z.literal('playback_cursor'),seq:z.number().int().positive(),source:playbackSourceSchema,playedSamples:z.number().int().nonnegative().max(Number.MAX_SAFE_INTEGER),sampleRate:z.number().int().min(8000).max(96000),reason:z.enum(['progress','pause','cancel','end'])}).strict();
export type PlaybackCursor=z.infer<typeof playbackCursorSchema>;
const captureFields={startSample:z.number().int().nonnegative().max(Number.MAX_SAFE_INTEGER),pcm:z.string().max(43692).regex(/^(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?$/)};
export const inputAudioSchema=z.object({type:z.literal('input_audio'),...captureFields}).strict();
export const playbackReferenceSchema=z.object({type:z.literal('playback_reference'),seq:z.number().int().positive(),...captureFields}).strict();
export const serverEventSchema = z.discriminatedUnion('type', [
  z.object({type:z.literal('speaker_state'),enrolling:z.boolean(),inputEpoch:z.number().int().nonnegative().optional(),primarySpeaker:z.number().int().min(0).max(255).optional()}),
  z.object({type:z.literal('speaker_turn'),utteranceId:z.number().int().nonnegative(),role:z.enum(['primary','guest','unknown']),speakerId:z.number().int().min(0).max(255).optional(),decision:z.enum(['assistant','background','uncertain']),reason:z.string().max(80)}),
  z.object({type:z.literal('listener_audio'),utteranceId:z.number().int().positive(),pcm:z.string().max(512000),sampleRate:z.number().int().min(8000).max(96000)}),
  z.object({type:z.literal('conversation'),status:z.enum(['normal','candidate','waiting'])}),
  z.object({type:z.literal('playback_control'),turnId:z.number().int().nonnegative(),controlId:z.number().int().positive(),action:z.enum(['pause','resume']),reason:z.enum(['candidate','false_candidate'])}),
  z.object({type:z.literal('call_info'),callId:z.string().uuid(),dialogueTiming:z.literal(1).optional()}),
  z.object({type:z.literal('memory_status'),callId:z.string().uuid(),status:z.enum(['connecting','ready','unavailable'])}),
  z.object({type:z.literal('memory_write'),callId:z.string().uuid(),turnId:z.number().int().nonnegative(),
    kind:z.enum(['input','delivery']),status:z.enum(['skipped','failed','incomplete','complete'])}),
  z.object({type:z.literal('memory_edit_result'),callId:z.string().uuid(),turnId:z.number().int().positive(),
    status:z.enum(['complete','unconfirmed','unavailable'])}),
  z.object({ type: z.literal('state'), state: callStateSchema,inputReady:z.boolean().optional() }),
  z.object({
    type: z.literal('transcript'),
    role: z.enum(['user', 'assistant']),
    text: z.string(),
    final: z.boolean(),
    turnId: z.number().int().nonnegative().optional(),
    speaker: z.string().max(80).optional(),
    answerModel: z.string().min(1).optional(),
    deliveryId: z.string().uuid().optional(),
    inputBoundary:z.object({inputEpoch:z.number().int().nonnegative(),endSample:z.number().int().nonnegative().safe(),basis:z.literal('vad')}).optional(),
  }),
  z.object({
    type: z.literal('audio'),
    turnId: z.number().int().nonnegative(),
    segmentId: z.number().int().min(-1),
    pcm: z.string(),
    sampleRate: z.number().int().positive(),
    text: z.string(),
  }),
  z.object({ type: z.literal('segment_end'), turnId: z.number().int(), segmentId: z.number().int().min(-1), text: z.string() }),
  z.object({ type: z.literal('audio_end'), turnId: z.number().int().nonnegative() }),
  z.object({ type: z.literal('interrupt'), turnId: z.number().int().nonnegative() }),
  z.object({
    type: z.literal('metric'),
    name: z.string(),
    value: z.number(),
    turnId: z.number().int().nonnegative().optional(),
  }),
  z.object({ type: z.literal('error'), message: z.string(), component: z.string().optional() }),
  z.object({ type: z.literal('ended'), reason: z.string() }),
]);

export const personaIdSchema = z.string().regex(/^[a-z0-9][a-z0-9_-]{0,63}$/);
export const personaCatalogSchema = z.object({
  projectId: personaIdSchema,
  name: z.string(),
  defaultPersonaId: personaIdSchema,
  personas: z.array(z.object({ id: personaIdSchema, name: z.string(), description: z.string().optional(), voice: z.string(), ttsConfigured: z.boolean() })).min(1),
  protectedModeV1: z.literal(1).optional(),
});
export type PersonaCatalog = z.infer<typeof personaCatalogSchema>;

export const startMessageSchema = z.object({
  type: z.literal('start'),
  mode: z.enum(['voice', 'text']),
  sampleRate: z.union([z.literal(8000),z.literal(16000),z.literal(24000),z.literal(44100),z.literal(48000)]),
  // Older voice clients send a demo scenario. The speech API has no domain scenarios.
  scenario: z.string().max(32).optional(),
  personaId: personaIdSchema.optional(),
  instructions: z.string().trim().min(1).max(4000).optional(),
  greeting: z.string().trim().min(1).max(500).optional(),
  listenerFeedback: z.literal(true).optional(),
  playbackFlowControl: z.literal(true).optional(),
  playbackTelemetry: z.literal(1).optional(),
  speakerRouting: z.literal(1).optional(),
  protectedModeV1: z.literal(1).optional(),
}).strict();
export type StartMessage = z.infer<typeof startMessageSchema>;

const memoryEditAction=z.discriminatedUnion('kind',[
  z.object({kind:z.literal('forget')}).strict(),
  z.object({kind:z.literal('replace'),text:z.string().trim().min(1).max(MAX_UTTERANCE_CHARS)}).strict(),
]);
export type MemoryEditAction=z.infer<typeof memoryEditAction>;

export const clientEventSchema = z.discriminatedUnion('type', [
  diagnosticMessage,playbackAckSchema,playbackCursorSchema,inputAudioSchema,playbackReferenceSchema,
  z.object({type:z.literal('enroll_speaker')}).strict(),
  z.object({type:z.literal('listener_started'),utteranceId:z.number().int().positive()}).strict(),
  startMessageSchema,
  z.object({ type: z.literal('playback_progress'), turnId: z.number().int().nonnegative(), playedMs: z.number().int().nonnegative().max(Number.MAX_SAFE_INTEGER) }).strict(),
  z.object({ type: z.literal('text'), text: z.string().trim().min(1).max(MAX_UTTERANCE_CHARS) }).strict(),
  z.object({type:z.literal('memory_edit'),callId:z.string().uuid(),turnId:z.number().int().positive().safe(),
    action:memoryEditAction}).strict(),
  z.object({ type: z.literal('interrupt') }).strict(),
  z.object({ type: z.literal('shown'), turnId:z.number().int().nonnegative(),deliveryId:z.string().uuid() }).strict(),
  z.object({
    type: z.literal('played'),
    turnId: z.number().int().nonnegative(),
    segmentId: z.number().int().min(-1),
    text: z.string().max(4000).optional(),
  }).strict(),
  z.object({ type: z.literal('playback_done'), turnId: z.number().int().nonnegative() }).strict(),
  z.object({ type: z.literal('mute'), muted: z.boolean() }).strict(),
  z.object({ type: z.literal('end') }).strict(),
]);

export type CallState = z.infer<typeof callStateSchema>;
export type ServerEvent = z.infer<typeof serverEventSchema>;

export function answerModelLabel(id: string) {
  const name = id.split('/').at(-1)?.toLowerCase();
  if (name?.startsWith('qwen')) return 'Qwen';
  if (name?.startsWith('ministral')) return 'Ministral';
  if (name?.startsWith('glm')) return 'GLM';
  return id;
}
export type ClientEvent = z.infer<typeof clientEventSchema>;


export type ProviderStatuses = {
  stt: boolean;
  tts: boolean;
  llm: boolean;
};

export function providerStatusFromHealth(value: unknown): ProviderStatuses {
  const health = (value ?? {}) as {
    llm?: { reachable?: unknown };
    ollama?: { reachable?: unknown };
    stt?: { configured?: unknown };
    tts?: { configured?: unknown };
  };

  return {
    stt: health.stt?.configured === true,
    tts: health.tts?.configured === true,
    llm: (health.llm ?? health.ollama)?.reachable === true,
  };
}
