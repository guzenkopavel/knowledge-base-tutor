import { randomUUID } from 'node:crypto';

export type DeliveredMessage=Readonly<{text:string;played:number;shown:number}>;
type QuestionSpan=Readonly<{start:number;end:number;text:string}>;
export type DeliveredQuestion=QuestionSpan&Readonly<{version:string}>;
export type TurnDelivery=Readonly<{
  turnId:number;
  modality:'voice'|'text';
  reaction?:DeliveredMessage;
  answer?:DeliveredMessage;
  question?:DeliveredQuestion;
}>;

type Segment={text:string;played:boolean};
type Display={id:string;text:string;shown:boolean};
type Turn={
  id:number;
  version?:string;
  modality:'voice'|'text';
  localOnly:boolean;
  segments:Map<number,Segment>;
  issued:Set<number>;
  reaction?:Display;
  answer?:Display;
  question?:QuestionSpan;
};

// Only exact spans of the final text count. A change in pronunciation or normalization
// is not evidence that the whole segment (or a guessed number of words) was heard.
function prefix(turn:Turn,text:string):string{
  let offset=0;
  for(let i=0;;i++){
    const segment=turn.segments.get(i);
    if(!segment?.played||!segment.text.trim())break;
    const start=offset+(text.slice(offset).match(/^\s*/u)?.[0].length??0);
    const words=segment.text.trim();
    if(!text.startsWith(words,start))break;
    offset=start+words.length;
  }
  return text.slice(0,offset);
}

/** A single verified user turn. Only server-issued identifiers are acknowledged. */
export class MemoryDelivery {
  private turn?:Turn;
  constructor(private readonly submit:(delivery:TurnDelivery)=>void){}
  begin(id:number,modality:Turn['modality'],localOnly=false){
    this.turn={id,modality,localOnly,segments:new Map(),issued:new Set()};
  }
  /** Register the span in the final answer, using Unicode code point offsets. */
  question(id:number,span:QuestionSpan){
    const t=this.turn;
    if(!t||t.id!==id||t.question||!Number.isInteger(span.start)||span.start<0||
      !span.text.trim()||span.end!==span.start+[...span.text].length)return;
    t.question={...span};
    t.version=t.answer?.id??randomUUID();
  }
  display(id:number,kind:'answer'|'reaction',text:string){
    const t=this.turn;
    if(!t||id!==t.id||!text||t[kind])return;
    const version=(kind==='answer'?t.version:undefined)??randomUUID();
    t[kind]={id:version,text,shown:false};
    return version;
  }
  shown(id:number,version:string){
    const t=this.turn;
    if(!t||id!==t.id)return;
    for(const entry of [t.answer,t.reaction])if(entry?.id===version)entry.shown=true;
  }
  issued(id:number,index:number){
    const t=this.turn;
    if(t&&t.id===id&&index>=-1&&index<4096)t.issued.add(index);
  }
  segment(id:number,index:number,text:string){
    const t=this.turn;
    if(!t||t.id!==id||!t.issued.has(index)||t.segments.has(index))return;
    t.segments.set(index,{text,played:false});
  }
  displayed(id:number){
    const t=this.turn;
    return !!t&&t.id===id&&!!t.answer?.shown&&(!t.reaction||t.reaction.shown);
  }
  active(id:number){return this.turn?.id===id;}
  played(id:number,index:number){
    const t=this.turn;
    if(!t||t.id!==id)return false;
    const item=t.segments.get(index);
    if(!item||item.played)return false;
    item.played=true;return true;
  }
  finish(partial='',onQuestion?:(turnId:number,question:DeliveredQuestion)=>void,onAnswer?:(turnId:number)=>void){
    const t=this.turn;
    if(!t)return;
    this.turn=undefined;
    const clip=t.segments.get(-1);
    const reaction=t.reaction?.text??clip?.text??'';
    const answer=t.answer?.text??partial;
    const heard=prefix(t,answer);
    const span=t.question;
    let question:DeliveredQuestion|undefined;
    if(span&&t.version){
      const final=[...answer];
      const prefixLength=t.modality==='voice'?[...heard].length:t.answer?.shown?final.length:0;
      if(prefixLength>=span.end&&final.slice(span.start,span.end).join('')===span.text)
        question={...span,version:t.version};
    }
    const heardClip=clip?.played&&clip.text===reaction?reaction:'';
    const message=(text:string,played:string,shown=false):DeliveredMessage|undefined=>
      text?{text,played:[...played].length,shown:shown?[...text].length:0}:undefined;
    if(!t.localOnly)this.submit({turnId:t.id,modality:t.modality,reaction:message(reaction,heardClip,t.reaction?.shown),
      answer:message(answer,heard,t.answer?.shown),...(question&&{question})});
    if(question)onQuestion?.(t.id,question);
    if(!span&&t.answer&&(t.modality==='voice'?heard===answer:t.answer.shown))onAnswer?.(t.id);
    // The local history follows the modality in which this conversation took place.
    return t.modality==='voice'?[heardClip,heard].filter(Boolean).join(' '):
      [t.reaction,t.answer].filter(entry=>entry?.shown).map(entry=>entry!.text).join(' ');
  }
}
