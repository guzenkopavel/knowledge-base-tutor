import {z} from 'zod';

const id=z.string().min(1).max(256);
const count=z.number().int().nonnegative().safe();
const text=z.string().max(8192);
const open=z.strictObject({type:z.literal('course.v1.open'),ticket:z.string().min(1).max(4096),callId:id});
export const courseControl=z.discriminatedUnion('type',[
  open,
  z.strictObject({type:z.literal('course.v1.speak'),deliveryId:id,voice:z.enum(['auto','en','ru']).optional()}),
  z.strictObject({type:z.literal('course.v1.stop')}),
  z.strictObject({type:z.literal('course.v1.mute'),muted:z.boolean()}),
  z.strictObject({type:z.literal('course.v1.played'),playbackId:id,segment:count,playedSamples:count}),
]);
const envelope={callId:id,turnId:id,seq:count.positive(),inputRev:count,generation:count,deliveryId:id,scopeRev:id};
const base=z.strictObject(envelope);
export const courseEvent=z.union([
  open,
  base.extend({type:z.enum(['course.v1.start','course.v1.speak','course.v1.lease','course.v1.closed'])}),
  base.extend({type:z.literal('course.v1.interrupted'),playbackId:id}),
  base.extend({type:z.literal('course.v1.partial'),text}),
  base.extend({type:z.literal('course.v1.final'),text,author:z.enum(['verified','unknown','echo']),end:z.enum(['complete','uncertain'])}),
  base.extend({type:z.literal('course.v1.playback'),playbackId:id,contentRev:id,segment:count,
      playedSamples:count,totalSamples:count.positive(),sampleRate:count.positive(),spanStart:count,spanEnd:count,complete:z.boolean()}),
]);
export const admission=z.object({status:z.literal('accepted'),generation:count,scopeRev:id,deliveryId:id});
export const decision=z.object({status:z.enum(['accepted','review','duplicate','stale']),
  operationId:id.optional(),intent:z.enum(['answer','clarify','repeat','explain','sample','personal','ignore','dispute']).optional(),
  turnId:id.optional(),inputRev:count.optional(),text:text.optional()});
export const speech=z.object({status:z.literal('accepted'),text:text.min(1),contentRev:id,protected:z.boolean().default(true)});
export const courseOutput=z.discriminatedUnion('type',[
  z.strictObject({type:z.literal('course.v1.ready'),callId:id}),
  z.strictObject({type:z.literal('course.v1.start'),turnId:id}),
  z.strictObject({type:z.literal('course.v1.partial'),turnId:id,inputRev:count,text}),
  z.strictObject({type:z.literal('course.v1.final'),turnId:id,inputRev:count,text,decision}),
  z.strictObject({type:z.literal('course.v1.audio'),playbackId:id,deliveryId:id,segment:count,pcm:z.string().max(131072),sampleRate:count.positive()}),
  z.strictObject({type:z.literal('course.v1.audioEnd'),playbackId:id}),
  z.strictObject({type:z.literal('course.v1.interrupted'),playbackId:id}),
  z.strictObject({type:z.literal('course.v1.error'),code:z.enum(['authority','protocol','stt','tts','stale','unavailable'])}),
]);
export type CourseEvent=z.infer<typeof courseEvent>;
export type CourseOutput=z.infer<typeof courseOutput>;
export type CourseControl=z.infer<typeof courseControl>;
