import {z} from 'zod';
export const diagnosticMessage=z.object({
  type:z.literal('diagnostic'),
  name:z.enum(['playback.started','latency.first_audio','latency.first_content_audio','latency.content_end','playback.paused','playback.resumed','playback.control_stale','playback.overflow','audio.ready','audio.state','microphone.summary','microphone.ended','microphone.muted','playback.scheduled','playback.underrun','playback.interrupt','playback.segment_played','playback.done','audio.rejected','marker']),
  detail:z.record(z.string().max(40),z.union([z.string().max(250),z.number().finite(),z.boolean()])).refine(value=>Object.keys(value).length<=16),
}).strict();
export type DiagnosticName=z.infer<typeof diagnosticMessage>['name'];
export type DiagnosticDetail=z.infer<typeof diagnosticMessage>['detail'];
export type AudioTrace=(name:DiagnosticName,detail:DiagnosticDetail)=>void;
