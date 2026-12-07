export const idPattern = /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$/
export const styles: Record<string, readonly string[]> = {
  address: ['formal','familiar'], warmth: ['reserved','warm'], directness: ['gentle','direct'],
  register: ['business','neutral','conversational','literary'], length: ['compact','balanced','detailed'],
  reasoning: ['examples','analytical','questions'], pressure: ['steady','expressive'],
  humor: ['off','light'], initiative: ['wait','suggest'],
}
type Obj = Record<string, unknown>
const object = (v: unknown): v is Obj => typeof v === 'object' && v !== null && !Array.isArray(v)
const keys = (v: Obj, allowed: string[], required: string[]) => Object.keys(v).every(k => allowed.includes(k)) && required.every(k => k in v)
const str = (v: unknown, max: number) => typeof v === 'string' && v.length > 0 && [...v].length <= max
const list = (v: unknown, max: number, predicate: (v: unknown) => boolean, unique = false) => Array.isArray(v) && v.length <= max && v.every(predicate) && (!unique || new Set(v).size === v.length)
export const id = (v: unknown): v is string => typeof v === 'string' && idPattern.test(v)
export const rev = (v: unknown, min = 1): v is number => typeof v === 'number' && Number.isSafeInteger(v) && v >= min && v < Number.MAX_SAFE_INTEGER
export function style(v: unknown): v is Record<string, string> {
  return object(v) && Object.entries(v).every(([k, value]) => typeof value === 'string' && Object.hasOwn(styles,k) && styles[k]!.includes(value))
}
export function card(v: unknown): v is Obj {
  if (!object(v) || !keys(v, ['name','biography','age_band','profession','domains','knowledge_limits','tone','goals','examples','editable'],
    ['name','age_band','profession','domains','tone','editable'])) return false
  return str(v.name,120) && typeof v.age_band === 'string' && ['child','adolescent','adult','older_adult','unspecified'].includes(v.age_band) &&
    str(v.profession,160) && list(v.domains,24, x => str(x,80),true) && style(v.tone) &&
    list(v.editable,9,x => typeof x === 'string' && Object.hasOwn(styles,x),true) &&
    (!('biography' in v) || str(v.biography,2000)) &&
    (!('knowledge_limits' in v) || list(v.knowledge_limits,16,x => str(x,200))) &&
    (!('goals' in v) || list(v.goals,12,x => str(x,160))) &&
    (!('examples' in v) || list(v.examples,8,x => object(x) && keys(x,['situation','reply'],['situation','reply']) && str(x.situation,160) && str(x.reply,400)))
}
export function command(v: unknown, kind: 'create' | 'publish' | 'retire' | 'variant' | 'resolve'): v is Obj {
  if (!object(v)) return false
  if (kind === 'create') return keys(v,['persona_id','visibility','card'],['persona_id','visibility','card']) && id(v.persona_id) && typeof v.visibility === 'string' && ['private','tenant'].includes(v.visibility) && card(v.card)
  if (kind === 'publish') return keys(v,['expected_revision','card'],['expected_revision','card']) && rev(v.expected_revision) && card(v.card)
  if (kind === 'retire') return keys(v,['expected_revision'],['expected_revision']) && rev(v.expected_revision)
  if (kind === 'variant') return keys(v,['expected_revision','base_revision','overrides'],['expected_revision','base_revision','overrides']) && rev(v.expected_revision,0) && rev(v.base_revision) && style(v.overrides)
  return keys(v,['base_revision','variant_id','expected_variant_revision'],[]) && (!('base_revision' in v) || rev(v.base_revision)) && (!('variant_id' in v) || id(v.variant_id)) && (!('expected_variant_revision' in v) || ('variant_id' in v && rev(v.expected_variant_revision)))
}
