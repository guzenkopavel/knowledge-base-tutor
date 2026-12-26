import {z} from 'zod';

const id=z.string().min(1).max(256);
const count=z.number().int().nonnegative().safe();
const text=z.string().max(8192);
const request={requestId:id};
const playback={...request,playbackId:id};
const open=z.strictObject({type:z.literal('course.v2.open'),ticket:z.string().min(1).max(4096),callId:id});
export const courseControl=z.discriminatedUnion('type',[
  open,
  z.strictObject({type:z.literal('course.v2.speak'),...request,deliveryId:id,contentRev:id,voice:z.enum(['auto','en','ru']).optional()}),
  z.strictObject({type:z.literal('course.v2.stop'),...request}),
  z.strictObject({type:z.literal('course.v2.mute'),muted:z.boolean()}),
  z.strictObject({type:z.literal('course.v2.played'),...playback,segment:count,playedSamples:count}),
]);
const envelope={callId:id,turnId:id,seq:count.positive(),inputRev:count,generation:count,deliveryId:id,scopeRev:id};
const base=z.strictObject(envelope);
// Output authorization and cursors have a per-request sequence independent of microphone input.
const issue=z.strictObject({...playback,callId:id,generation:count,scopeRev:id,deliveryId:id,contentRev:id,seq:count.positive()});
export const courseEvent=z.union([
  open,
  base.extend({type:z.enum(['course.v2.start','course.v2.lease','course.v2.closed'])}),
  issue.extend({type:z.enum(['course.v2.speak','course.v2.interrupted'])}),
  base.extend({type:z.literal('course.v2.partial'),text}),
  base.extend({type:z.literal('course.v2.final'),text,author:z.enum(['verified','unknown','echo']),end:z.enum(['complete','uncertain'])}),
  issue.extend({type:z.literal('course.v2.playback'),segment:count,
      playedSamples:count,totalSamples:count.positive(),sampleRate:count.positive(),spanStart:count,spanEnd:count,complete:z.boolean()}),
]);
export const admission=z.object({status:z.literal('accepted'),generation:count,scopeRev:id,deliveryId:id});
export const decision=z.object({status:z.enum(['accepted','review','duplicate','stale']),
  operationId:id.optional(),intent:z.enum(['answer','clarify','repeat','explain','sample','personal','ignore','dispute']).optional(),
  turnId:id.optional(),inputRev:count.optional(),text:text.optional()});
export const externalTts=z.strictObject({
  version:z.literal(1), allowed:z.boolean(), purpose:z.enum(['card','feedback','role','personal']),
});
export const speech=z.object({status:z.literal('accepted'),text:text.min(1),contentRev:id,protected:z.boolean().default(true),externalTts:externalTts.optional()});
export const courseOutput=z.discriminatedUnion('type',[
  z.strictObject({type:z.literal('course.v2.ready'),callId:id}),
  z.strictObject({type:z.literal('course.v2.start'),turnId:id}),
  z.strictObject({type:z.literal('course.v2.partial'),turnId:id,inputRev:count,text}),
  z.strictObject({type:z.literal('course.v2.final'),turnId:id,inputRev:count,text,decision}),
  z.strictObject({type:z.literal('course.v2.speaking'),...playback}),
  z.strictObject({type:z.literal('course.v2.audio'),...playback,spanStart:count,spanEnd:count,deliveryId:id,segment:count,pcm:z.string().max(131072),sampleRate:count.positive()}),
  z.strictObject({type:z.literal('course.v2.audioEnd'),...playback}),
  z.strictObject({type:z.literal('course.v2.interrupted'),...playback}),
  z.strictObject({type:z.literal('course.v2.error'),requestId:id.optional(),code:z.enum(['authority','protocol','stt','tts','stale','unavailable'])}),
]);
export type CourseEvent=z.infer<typeof courseEvent>;
export type CourseOutput=z.infer<typeof courseOutput>;
export type CourseControl=z.infer<typeof courseControl>;
