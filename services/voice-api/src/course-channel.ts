import {courseEvent, type CourseEvent} from '@voice/voice-protocol/course-v1';

import * as live from '@voice/voice-protocol/course-v2';

export class CourseTransportError extends Error {}

export type Ingress=(event:CourseEvent, signal:AbortSignal)=>Promise<unknown>;
export type LiveIngress=(event:live.CourseEvent,signal:AbortSignal,external?:boolean)=>Promise<unknown>;

// Only the service process may choose this URL. No bearer in the browser or
// forwarded redirects. The origin of the Web client is checked separately.
export function courseChannel(origin:string,secret:string):Ingress & LiveIngress{
  if(!/^http:\/\/127\.0\.0\.1:\d{1,5}$/.test(origin)||secret.length<32)throw Error('Invalid Courses service credentials');
  return async (event,signal,external=false)=>{
    const v2=event.type.startsWith('course.v2.');
    const kind=event.type.split('.')[2];
    const started=performance.now();
    // Slower writes must still be authorized before they produce any effect.
    // No automatic retries. Queue dependent events behind the same lease
    // read, without extending the lifetime of any actual authorization.
    const write=kind==='playback'||kind==='interrupted'||kind==='start';
    // Speak performs a fresh permission check, including the Library. Keep
    // the request bounded while allowing the same time as a lease check.
    // Every packet still requires its own authorization.
    const deadline=AbortSignal.timeout(kind==='final'?30000:(write||kind==='lease'||(v2&&(kind==='speak'||kind==='open')))?15000:5000);
    let outcome='transport';
    try{
      const res=await fetch(origin+(v2?'/internal/course-v2/turn-events':'/internal/course-v1/turn-events'),{
        method:'POST',redirect:'error',signal:AbortSignal.any([signal,deadline]),
        headers:{Authorization:'Bearer '+secret,'Content-Type':'application/json',
          ...(external && v2 && kind==='speak'?{'X-Course-TTS':'1'}:{})},
        body:JSON.stringify((v2?live.courseEvent:courseEvent).parse(event)),
      });
      outcome=String(res.status);
      if(!res.ok){await res.body?.cancel();throw Error('Course lease unavailable');}
      return await res.json();
    }catch(error){
      if(deadline.aborted||outcome==='transport'||outcome.startsWith('5'))
        throw new CourseTransportError('Courses unavailable');
      throw error;
    }finally{
      if(process.env.COURSE_VOICE_TIMINGS==='1')
        console.info('course ingress',event.type,signal.aborted?'cancelled':deadline.aborted?'timeout':outcome,Math.round(performance.now()-started),'ms');
    }
  };
}
