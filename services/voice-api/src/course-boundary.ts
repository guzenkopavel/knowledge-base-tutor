import {russianTurnHint} from './conversation-policy.ts';
import type {VoiceEvent} from './voice-input.ts';

type Endpoint=Extract<VoiceEvent,{type:'endpoint'}>;
const normalize=(s:string)=>s.toLowerCase().replace(/[^\p{L}\p{N}]+/gu,' ').trim();

// Evidence stays within one authorized microphone lease. Never infer a profile identity.
export class CourseBoundary {
  private primary?:number;
  private epoch?:number;
  constructor(private readonly diarized:boolean, private readonly live=false){}
  classify(e:Endpoint,recentOutput:string,confidence:number|null){
    const s=normalize(e.text),recent=normalize(recentOutput);
    const speaker=e.speakerEvidence;
    let author:'verified'|'unknown'|'echo'='verified';
    if(!s||this.diarized&&!speaker)author='unknown';
    if(recent&&s&&(' '+recent+' ').includes(' '+s+' '))author='echo';
    if(author==='verified'&&speaker){
      if(!speaker.complete||speaker.overlap||speaker.speakers.length!==1||
         (speaker.confidence!==null&&speaker.confidence<0.75)){
        author='unknown';
      }else{
        this.primary??=speaker.speakers[0];
        this.epoch??=speaker.inputEpoch;
        if(this.epoch!==speaker.inputEpoch||this.primary!==speaker.speakers[0])author='unknown';
      }
    }
    const hint=russianTurnHint(e.text);
    const unfinished=hint==='wait'||hint==='incomplete'||/(?:^| )(?:can i|could i|have|one|two|a|an|the|sorry|and|or|но|и|или|простите|то есть)$/u.test(s);
    const uncertain=/^[a-z]$/i.test(s)||unfinished||e.reason==='watchdog'||(confidence!==null&&confidence<0.75)||
      /\b(?:one|two|\d+)\b.*\b(?:one|two|\d+)\b/iu.test(s)||e.boundary?.review==='incomplete';
    // A stable acoustic endpoint already included a silence window. Keep the
    // continuation guard for unfinished fragments and all uncertain hypotheses.
    const clear=this.live&&author==='verified'&&!uncertain&&e.reason==='smart_turn';
    return {author,end:uncertain?'uncertain' as const:'complete' as const,waitMs:unfinished?1600:clear?100:420};
  }
}
