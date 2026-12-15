import type { Trace } from '../diagnostics.ts';
import type { VoiceTone,VoicePace } from '../voice-delivery.ts';
import type { VoiceBehaviorContext } from '../voice-behavior.ts';
import type { AppliedDelivery, RecipeRef } from '../voice-capabilities.ts';

/** HTTP 403 from speech synthesis only. Never include a provider response body. */
export class SpeechForbiddenError extends Error {}

/** All adapters emit PCM16 mono; sampleRate is the actual decoded rate. */
export type SpeechChunk={pcm:string;sampleRate:number;segmentId:number;text:string};
export type SpeechOptions={key:string;model:string;voice:string;url:string;instruction?:string;tone?:VoiceTone;pace?:VoicePace;
  signal:AbortSignal;trace?:Trace;behavior?:VoiceBehaviorContext;language?:string;delivery?:AppliedDelivery;
  /** Speech for an answer in a call, including speculative audio for that answer. */
  conversationReply?:boolean;
  /** Live first segment only. Zero or unset disables retry. */
  firstAudioRetryMs?:number;
  /** A recorded laugh already started dispatch in this turn, irrespective of who selected it. */
  afterLaugh?:boolean;
  /** Main call only. Estimated playout left in the previous segment. */
  playoutRemainingMs?:()=>number;
  /** Internal offline route, validated against the explicit capability registry. Never model text. */
  nativeRecipe?:RecipeRef;
  owner?:string;quota?:{group:string;kind?:'useful'|'prefetch';maxConcurrent?:number};
  onDelivery?:(segmentId:number,delivery:AppliedDelivery)=>void;
  onAudio:(chunk:SpeechChunk)=>unknown;onSegmentEnd:(id:number,text:string)=>void;
};
export type SpeechSession={append:(text:string)=>void;finish:()=>Promise<void>;readonly done:Promise<void>;close:()=>void};
