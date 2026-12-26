import { readFileSync } from 'node:fs'
import { normalize, type Playback, type Profile } from '../../apps/courses-web/tests/latency-memory-voice-logic.ts'

export type Outcome = 'confirmed'|'unproven'|'failed'
// The same reviewed scenario is consumed by the Python evidence verifier.
type ScenarioRow = {id:string;kind:string;scope:string;voice:Profile|null}
const scenario = JSON.parse(readFileSync(new URL('./scenario-at03.json',import.meta.url),'utf8')) as ScenarioRow[]
if (!Array.isArray(scenario) || scenario.length!==23 ||
    new Set(scenario.map(s=>s.id)).size!==scenario.length ||
    scenario.some(s=>!['message','window','grade','next'].includes(s.kind) ||
      (s.voice!==null&&!['L','G','X','F'].includes(s.voice)))) throw Error('Invalid scenario')
export type Step = {id:string; kind:'message'|'window'|'grade'|'next'; scope:string; voice?:Profile}
export const steps:readonly Step[] = scenario.map(s=>({
  id:s.id, kind:s.kind as Step['kind'],scope:s.scope,...(s.voice?{voice:s.voice}:{})
}))

// Semantic uncertainty is recorded while independently safe checks continue.
// An integrity or transport exception stops before the next operation.
export async function runSteps(
  perform:(step:Step)=>Promise<Outcome>,
  checkpoint:(step:Step, outcome:Outcome)=>Promise<void>|void,
  onFailure?:(step:Step,error:unknown)=>void,
) {
  const results:{step:string;status:Outcome}[]=[]
  for (const step of steps) {
    let status:Outcome
    try {
      status=await perform(step)
      if (status!=='confirmed' && status!=='unproven') throw Error('Invalid outcome')
    } catch (error) {
      onFailure?.(step,error)
      status='failed'
    }
    await checkpoint(step,status)
    results.push({step:step.id,status})
    if (status==='failed') break
  }
  return {status:results.length===steps.length && results.every(r=>r.status==='confirmed')
    ? 'complete' as const : 'unproven' as const, results}
}

// A narrow grammatical check. A keyword alone cannot establish weather
// meaning. Ambiguous wording stays unproven for independent review.
export function weatherLine(text:string, minWords=8, maxWords=12):string|undefined {
  const lines=text.match(/(?:^|\s)([A-Z][A-Za-z ,'-]{8,140}[.!?])(?=\s|$)/g)??[]
  const candidates=lines.map(s=>s.trim()).filter(s=>{
    const n=s.match(/[A-Za-z]+(?:'[A-Za-z]+)?/g)?.length??0
    if(n<minWords||n>maxWords||/cats and dogs|rain check|rain on|under the weather|weather the storm|when it rains/i.test(s))return false
    return /\b(?:sky|weather|temperature|breeze|wind|clouds?|sun|rain|snow)\s+(?:is|are|looks?|feels?)\s+(?:very\s+|quite\s+|rather\s+)?(?:clear|bright|dark|grey|gray|cloudy|sunny|windy|cold|warm|hot|cool|foggy|rainy|snowy|gentle|strong|light|falling|blowing|shining)\b/i.test(s) ||
      /\bit(?:'s| is| was)\s+(?:very\s+|quite\s+|rather\s+)?(?:sunny|cloudy|windy|rainy|snowy|cold|warm|hot|raining|snowing|foggy)\b/i.test(s) ||
      /\b(?:cool|warm|cold|gentle|strong|light|soft)\s+(?:breeze|wind)\s+(?:is\s+)?(?:blowing|flows?|feels?)\b/i.test(s)
  })
  return candidates.length===1 && text.trim()===candidates[0] ? candidates[0] : undefined
}
// Distinguish a new weather observation from a reordered paraphrase.
function weatherFeatures(line:string) {
  const features:string[]=[]
  if (/\b(?:sunny|sun|clear|bright)\b/i.test(line)) features.push('sun')
  if (/\b(?:cloudy|clouds?|foggy)\b/i.test(line)) features.push('cloud')
  if (/\b(?:rain|raining|rainy)\b/i.test(line)) features.push('rain')
  if (/\b(?:snow|snowing|snowy)\b/i.test(line)) features.push('snow')
  if (/\b(?:wind|windy|breeze|blowing)\b/i.test(line)) features.push('wind')
  if (/\b(?:cold|warm|hot|cool|temperature)\b/i.test(line)) features.push('temperature')
  return features
}
export function exampleMatches(mode:'first'|'repeat'|'other', text:string, first?:string) {
  if(mode==='repeat') return !!first && (text===first || (!!weatherLine(text)&&weatherLine(text)===weatherLine(first)))
  const line=mode==='other'?weatherLine(text,4,15):weatherLine(text)
  if(!line)return false
  if(mode==='first')return true
  const prior=first&&weatherLine(first)
  return !!prior && normalize(line)!==normalize(prior) &&
    weatherFeatures(line).some(f=>!weatherFeatures(prior).includes(f))
}

export function safeReceipt(value:unknown) {
  if (!value || typeof value!=='object') return false
  const p=value as Record<string,unknown>
  if (p.journal!==true || p.provenance!==true || p.failure!==null) return false
  if (p.commitmentState==='unproven') return p.commitments===false
  if (p.commitments!==true) return false
  if (p.commitmentState==='not_required')
    return p.expectedCommitments===null && p.observedCommitments===null
  return p.commitmentState==='confirmed' && Number.isSafeInteger(p.expectedCommitments) &&
    Number.isSafeInteger(p.observedCommitments) && Number(p.expectedCommitments)>=0 &&
    Number(p.expectedCommitments)<=3 && p.expectedCommitments===p.observedCommitments
}

// The Python window verifier authenticates this opaque token on reuse.
// Check its bounded wire shape here and preserve it byte-for-byte.
export function boundaryToken(value:unknown):value is string {
  return typeof value==='string' && value.length<=4096 &&
    /^[A-Za-z0-9_-]+={0,2}\.[a-f0-9]{64}$/.test(value)
}

// A received packet can precede scheduling in the browser. It may be absent
// from the PCM snapshot only while its acknowledged output cursor is zero.
export function matchesScheduledPrefix(playback:Playback,segments:{
  playback:string;delivery:string;segment:number;samples:number
}[]) {
  if (!segments.length || segments.length>playback.frames.length || playback.invalid ||
      playback.frames.slice(segments.length).some(f=>(playback.played[f.segment]??0)>0)) return false
  return segments.every((s,i)=>s.playback===playback.frames[i].playbackId &&
    s.delivery===playback.frames[i].deliveryId && s.segment===i && s.samples===playback.frames[i].samples) &&
    segments.reduce((n,s)=>n+s.samples,0)>playback.cursor
}
