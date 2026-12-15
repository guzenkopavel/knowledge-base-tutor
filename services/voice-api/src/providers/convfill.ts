// The authors' Gemma checkpoint uses a separate knowledge turn for public
// Reasoner output. Ollama's raw mode preserves those training-time boundaries.
export const convfillModel = 'hf.co/zenglhardt/gemma3-270m-IT-ConvFill_gguf_q8:Q8_0';
export type InfillContext = { persona: string; user: string; heard: string; queued?: string; fact: string };
const clean = (text: string) => text.replace(/<[^<>]*>/g, ' ').trim();

export async function convfill(context: InfillContext, url: string, signal: AbortSignal): Promise<string> {
  const end = '<end_of_turn>\n';
  const prompt = '<start_of_turn>user\n' + clean(context.persona).slice(0, 1200) + '\nОтветь по-русски одной фразой. Сохрани слова и смысл полученного ответа.\n'
    + clean(context.user).slice(-600) + end
    + (context.heard ? '<start_of_turn>model\n' + clean(context.heard).slice(-300) + end : '')
    + '<start_of_turn>knowledge\n' + (context.queued ? 'В очереди звучания: '+clean(context.queued)+'. Продолжи сразу с факта. ' : '') + clean(context.fact) + end + '<start_of_turn>model\n';
  return generate(prompt, url, signal);
}

async function generate(prompt: string, url: string, signal: AbortSignal, choices?: string[]) {
  const endpoint = new URL('/api/generate', url);
  if (!['localhost', '127.0.0.1', '[::1]'].includes(endpoint.hostname)) throw new Error('ConvFill requires local Ollama');
  const response = await fetch(endpoint, {
    method: 'POST', signal, redirect:'error', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ model:convfillModel, raw:true, prompt, stream:false, keep_alive:'10m',
      ...(choices ? {format:{type:'string',enum:choices}} : {}),
      options:{temperature:0,num_predict:64,num_ctx:2048,stop:['<end_of_turn>', '<start_of_turn>', '<sil>']} }),
  });
  if (!response.ok) { await response.body?.cancel(); throw new Error('ConvFill unavailable'); }
  const result = await response.json() as {done?:boolean;done_reason?:string;response?:string};
  if (!result.done || (prompt && result.done_reason !== 'stop') || typeof result.response !== 'string') throw new Error('ConvFill incomplete');
  return result.response.trim();
}

export async function warmConvfill(url: string) {
  await generate('', url, AbortSignal.timeout(6000));
}

export type OpeningContext = {persona:string; user:string; previous:string; lastOpening?:string};
const words = (s:string) => s.toLowerCase().replace(/ё/g,'е').match(/[а-я]+/g) ?? [];
const compare = (s:string) => words(s).join(' ');

// Only reflect the speaker's topic before the reasoner supplies factual content.
// The model may write a new topical phrase; the constrained pass repairs poor
// Russian from the 270M checkpoint using the actual utterance and conversational acts.
const frames = ['Давай разберёмся, ', 'Посмотрим, ', 'Разберём, ', 'Сравним ', 'Давай сравним ', 'Обсудим '];
function groundedOpening(text:string, user:string) {
  if (!/^[А-ЯЁ][а-яёА-ЯЁ ,—-]{5,88}[.!]$/u.test(text)) return false;
  const frame=frames.find(f=>text.startsWith(f));
  if (!frame) return false;
  const topic=compare(text.slice(frame.length));
  if (/(?:^| )(у|и|на|для|с|по|к|в|или|а|что|не)$/.test(topic)) return false;
  return topic.length>=4 && topic.split(' ').length<=10 && (' '+compare(user)+' ').includes(' '+topic+' ');
}

export const editorialOpenings = {
  sympathy:'Жаль, что так вышло.',
  concern:'Понимаю, это тревожно.',
  happy:'Рада за тебя!',
  comparison:'Давай взвесим варианты.',
  explanation:'Давай по порядку.',
} as const;

function openingChoices(user:string) {
  const text=clean(user).replace(/[.!?…]+$/u,'').trim();
  const options:string[]=[];
  // Inflected words are copied in the grammatical position in which they occurred.
  const comparison=text.match(/(?:^|\s)(?:сравни(?:те)?|сравнить|сопоставь)\s+(.+)/iu)?.[1]?.split(/[,;:]|\s+по\s+(?:цене|стоимости|над[её]жности|качеству)/iu)[0];
  const question=text.match(/(?:^|[\s,])(почему|зачем|как|чем|откуда)\s+([^?!;]+)/iu);
  if(comparison)options.push('Сравним '+comparison+'.');
  if(question) options.push('Давай разберёмся, '+question[1].toLowerCase()+' '+question[2]+'.');
  const topical=options.filter(value=>groundedOpening(value,text));
  if(/обид|огорч|расстро|подвел|подвёл|тяж[её]л|груст/iu.test(text))topical.push(editorialOpenings.sympathy);
  if(/тревож|пережива|страшно|боюсь|волнуюсь/iu.test(text))topical.push(editorialOpenings.concern);
  if(/радуюсь|очень рада|очень рад|получилось|счастлива|счастлив/iu.test(text))topical.push(editorialOpenings.happy);
  if(/выбрать|выбор|решиться|решить|сравн/iu.test(text))topical.push(editorialOpenings.comparison);
  if(/подробно|по шагам|разбер[иём]|объясни|расскажи/iu.test(text))topical.push(editorialOpenings.explanation);
  return topical;
}

export async function convfillOpening(context:OpeningContext, url:string, signal:AbortSignal):Promise<string> {
  const user=clean(context.user).slice(-600);
  if(words(user).length<3 || /(?:одним словом|только ответ|кратко и без|без вступления)/iu.test(user)) return '';
  const instructions=clean(context.persona).slice(0,600);
  const previous=clean(context.previous).slice(-220);
  const incoming='<start_of_turn>user\n'+user+'<end_of_turn>\n';
  const knowledge=(hint:string)=>'<start_of_turn>knowledge\n'+hint+'<end_of_turn>\n<start_of_turn>model\n';
  const setup=instructions+' Ответь коротким русским откликом на тему. Факты сообщит основной голос. '
    +(previous?'Последнее услышанное собеседником: '+previous+'. ':'');
  const candidate=await generate(incoming+knowledge(setup+'Начни с темы вопроса или поддержи собеседника.'),url,signal);
  const choices=openingChoices(user).filter(s=>s!==context.lastOpening);
  if(candidate!==context.lastOpening && (groundedOpening(candidate,user) || choices.includes(candidate)))return candidate;
  if(!choices.length)return '';
  choices.push('');
  const encoded=await generate(incoming+knowledge(setup+'Выбери уместную реплику или тишину: '+JSON.stringify(choices)),url,signal,choices);
  const selection:unknown=JSON.parse(encoded);
  return typeof selection==='string' && choices.includes(selection) ? selection : '';
}

// The small pilot has no independent fact checker. Accept only the complete
// supplied sentence, optionally preceded by a short, neutral conversational cue.
export function groundedInfill(candidate: string, fact: string, reactionStarted: boolean): boolean {
  const norm = (text: string) => text.toLocaleLowerCase('ru').replace(/\s+/g, ' ').trim();
  const actual = norm(candidate), expected = norm(fact);
  if (!/[а-яё]/i.test(expected) || !actual.endsWith(expected) || /[<>]/.test(candidate)) return false;
  const lead = actual.slice(0, actual.length - expected.length);
  return !lead || (['смотри, ', 'вот, ', 'скажу так: '].includes(lead) && !reactionStarted);
}
