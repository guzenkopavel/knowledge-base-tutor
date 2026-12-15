import {z} from 'zod';

const calibration=z.array(z.object({
  stage:z.literal('submit'),route:z.enum(['parallel','reasoner']),load:z.union([z.literal(1),z.literal(3)]),
  samplesMs:z.array(z.number().int().positive().max(60000)).min(6).max(12),
}).strict()).max(4);
export type JevRoute='parallel'|'reasoner';

// Frozen timings from independent controls only. Never train on a live conversation.
export function forecastMs(raw:string|undefined,route:JevRoute,load:number|undefined) {
  if(!raw||raw.length>4096||!load)return;
  let input:unknown;
  try{input=JSON.parse(raw);}catch{return;}
  const data=calibration.safeParse(input);
  if(!data.success)return;
  const groups=data.data.filter(g=>g.route===route&&g.load===load);
  if(groups.length!==1)return;
  const values=groups[0].samplesMs.sort((a,b)=>a-b),mid=Math.floor(values.length/2);
  return Math.floor((values[mid]+values[Math.floor((values.length-1)/2)])/2);
}

export function clipDelayMs(duration:number|undefined,elapsed:number,forecast?:number){
  const earliest=forecast!==undefined&&duration!==undefined&&duration>0&&duration<=700?400:700;
  return Math.max(0,earliest-elapsed);
}

export function clipFits(duration:number,elapsed:number,forecast?:number){
  return forecast===undefined||elapsed+duration<forecast;
}

// Reject only clips that cannot fit even if the decision arrives immediately.
// The actual issue time is checked again after Jev and at the first audio packet.
export function canOfferClip(duration:number|undefined,elapsed:number,forecast:number){
  return duration!==undefined && duration>0 &&
    clipFits(duration,elapsed+clipDelayMs(duration,0,forecast),forecast);
}
