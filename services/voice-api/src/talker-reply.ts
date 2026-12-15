import type { Config } from './config.ts';
import type { Trace } from './diagnostics.ts';
import type { ChatMessage } from './providers/ollama.ts';
import type { createTalker } from './providers/talker.ts';
import type { VoiceReply } from './providers/cloud-reply.ts';
import type { Turn } from './turn.ts';
import type { VoiceBehaviorContext } from './voice-behavior.ts';
import type { VoiceDelivery } from './voice-delivery.ts';
import { seriousSituation } from './voice-expression.ts';

const budgetMs = 900;
const capacity = 3;
let active = 0;

export function mainModelOnly(config:Config){
  return config.TTS_PROVIDER==='grok'&&config.GROK_TTS_VOICE.toLowerCase()==='liora';
}

export function talkerEnabled(config: Config) {
  if(mainModelOnly(config))return false;
  if(config.VOICE_TALKER_MODE==='openrouter'&&!config.OPENROUTER_TALKER_MODEL)return false;
  return config.VOICE_TALKER_MODE !== 'off' && config.LLM_PROVIDER === 'openrouter'
    && config.OPENROUTER_LLM_MODEL === 'z-ai/glm-5.3-flash'
    && config.GLM_VOICE_OUTPUT === 'stream' && config.VOICE_PREEMPTIVE === 'off' && config.CONVFILL_MODE === 'off';
}

const smallTalk = /^(?:привет|привет привет|здравствуй|здравствуйте|доброе утро|добрый день|добрый вечер|спасибо|большое спасибо|спасибо большое|как (?:у тебя )?дела|как ты|у меня (?:вс[её] хорошо|хорошее настроение)|отлично|классно|hi|hello|hey|good (?:morning|afternoon|evening)|thank you|thanks|thanks a lot|how are you|i(?:'m| am) (?:good|fine|great))$/iu;
const shortOpening = /^(?:у меня (?:вопрос|есть вопрос)|можешь (?:мне )?помочь|что думаешь|как думаешь|а почему|можешь объяснить|i have a question|can you help(?: me)?|what do you think|but why|can you explain)$/iu;

const conversationalLeadIn = /^(?:(?:ну|так|а|да|нет|просто|слушай|слушайте|пожалуйста|well|so|please)\s+|(?:(?:потому что )?(?:я )?(?:спрашиваю|хочу спросить|интересуюсь))\s+)+/iu;
const socialVariants = [
  /^как (?:(?:у (?:тебя|вас)|сегодня|вообще|там|твои|ваши) )*дела(?: (?:у (?:тебя|вас)|сегодня|вообще|там))*$/iu,
  /^как (?:поживаешь|поживаете|ты там|сам[а]?)$/iu,
  /^у меня (?:вс[её] )?(?:нормально|хорошо|отлично)$/iu,
  /^спасибо (?:тебе|вам)(?: большое)?$/iu,
  /^how(?: are you(?: doing)?| is it going|'s it going)(?: today)?$/iu,
  /^(?:thanks|thank you) so much$/iu,
];

function conversationalTurn(input: string) {
  const words = input.replace(/[,–—:;]+/gu, ' ').replace(/\s+/gu, ' ').trim();
  if(words.split(' ').length>18)return false;
  const isSmallTalk = (part: string) => {
    const body = part.trim().replace(conversationalLeadIn, '');
    return smallTalk.test(body)||socialVariants.some(pattern=>pattern.test(body));
  };
  if(isSmallTalk(words))return true;
  const parts=input.split(/[,.!?…;]+/u).map(part=>part.trim()).filter(Boolean);
  return parts.length>1&&parts.length<=3&&parts.every(isSmallTalk);
}

// Only a standalone status. Comparisons ("тоже", "too"), tasks and follow-ups need the full history.
function socialStatus(text:string){
  const words=text.trim().replace(/[.!…]+$/u,'').replace(/[, \t]+/gu,' ');
  return /^(?:ну )?(?:да )?(?:у меня )?(?:вообще )?(?:вс[её] )?(?:норм|нормально|хорошо|отлично)(?: спасибо)?$/iu.test(words)||
    /^(?:yeah |yes )?(?:(?:i['’]m|i am) (?:doing )?(?:fine|good|great|okay)|all good)(?: thanks)?$/iu.test(words);
}

// STT can omit punctuation between a greeting and a check-in. Match the entire turn.
function checkIn(input:string) {
  const body=input.replace(/[,!?.…:;–—]+/gu,' ').replace(/\s+/gu,' ').trim()
    .replace(conversationalLeadIn,'')
    .replace(/^(?:привет(?:ик)?|здравствуй(?:те)?|доброе утро|добрый (?:день|вечер)|hi|hey|hello) /iu,'')
    .replace(conversationalLeadIn,'');
  return /^(?:приветик|(?:ты |вы )?(?:меня (?:слышишь|слышите)|(?:слышишь|слышите) меня)|как (?:меня слышно|(?:у тебя |тво[её] )?настроение|(?:проходит|прош[её]л) (?:твой |у тебя )?день|ты (?:сегодня|поживаешь))|ты (?:тут|здесь|на связи)|меня слышно)$/iu.test(body)
    || /^(?:can you hear me|are you there|how(?: is|'s|’s) your day(?: going)?|how are things)(?: now)?$/iu.test(body)
    || /^(?:как |how )/iu.test(body)&&conversationalTurn(body);
}

// Personal check-ins may need the product's register. Keep them out of the
// zero-read shortcut and never match an extra task or contextual suffix.
function personalCheckIn(text:string){
  const words=text.replace(/[,!?.…:;–—]+/gu,' ').replace(/\s+/gu,' ').trim()
    .replace(conversationalLeadIn,'').replace(/^(?:привет|здравствуй(?:те)?|hey|hello|hi) /iu,'');
  return /^(?:как (?:у (?:тебя|вас) )?(?:жизнь|делишки|настроение сегодня|день проходит|сегодня дела)|как (?:ты|вы) (?:себя чувствуешь|себя чувствуете|там поживаешь|там поживаете)|что у (?:тебя|вас) нового|чем (?:ты |вы )?(?:занимаешься|занимаетесь)|рад[а]? (?:тебя|вас) слышать)$/iu.test(words)||
    /^как (?:оно|(?:твой|ваш) день|(?:ты|вы) там сегодня|у (?:тебя|вас) сегодня настроение)$/iu.test(words)||
    /^(?:how (?:have you been|are you feeling|are things going|is everything)|how(?:['’]s| is) everything going|what['’]s (?:up|new with you)|good to hear (?:you|your voice))(?: today)?$/iu.test(words);
}

// Acknowledgements may close the topic. Never infer an action or accept a trailing task.
function acknowledgement(text:string){
  const words=text.trim().replace(/[.!…]+$/u,'').replace(/[,–—\s]+/gu,' ');
  return /^(?:ну )?(?:ладно|хорошо|понятно|понял[а]?|окей)(?: (?:ладно|хорошо|понятно|понял[а]?|окей))?(?: (?:не буду|спасибо))?$/iu.test(words)
    || /^(?:okay|alright|got it|i see|fair enough)(?: (?:thanks|got it|i won['’]t))?$/iu.test(words);
}

// No external facts are needed for a standalone greeting or closing. Short follow-ups
// such as "what do you think?" still need context, even when a Talker recognizes them.
export function socialTurnWithoutFacts(text:string){
  if(text.length>256)return false;
  const input=text.trim().replace(/[.!?…]+$/u,'');
  return conversationalTurn(input)||checkIn(input)||socialStatus(text)||acknowledgement(text);
}

export function talkerScope(text:string,history:ChatMessage[],cloud=false,social=false,expanded=false,lastHeard='') {
  const input = text.trim().replace(/[.!?…]+$/u, '').replace(/[^\S\n]+/g, ' ');
  if(history.slice(1).slice(-4).some(message=>seriousSituation.test(message.content)))return 'serious_context';
  if(smallTalk.test(input))return 'conversational';
  if(!cloud)return 'outside_talker_scope';
  if(input.length>256)return 'long_input';
  if(shortOpening.test(input)||conversationalTurn(input)||social&&socialStatus(text))return 'conversational';
  if(social&&expanded&&(checkIn(input)||personalCheckIn(input)))return 'check_in';
  if(social&&expanded&&acknowledgement(text)){
    const prior=history.at(-1);
    return lastHeard&&prior?.role==='assistant'&&prior.content.includes(lastHeard)?'acknowledgement':'missing_context';
  }
  return 'outside_talker_scope';
}

export function talkerEligible(text:string,history:ChatMessage[],cloud=false,social=false) {
  return talkerScope(text,history,cloud,social)==='conversational';
}

const cloudRole = 'You are the fast Talker speaking as the same assistant as the Reasoner. ' +
  'For a self-contained conversational turn, reply directly in a natural sentence of at most ten words. ' +
  'Greetings, thanks and asking how you are usually stand on their own, including rephrased or repeated ones. Match the language of the latest user message. ' +
  'When the user says how they are doing, respond to what they shared. Only describe how you are if the user asks. ' +
  'Return exactly DEFER for a substantive or ambiguous question, a sensitive topic, or a follow-up that relies on earlier details. ' +
  'Let the Reasoner ask any clarifying question for those turns. ' +
  'Return exactly DEFER_WAIT only when the user has asked for a specific task that would benefit from an acknowledgment during a noticeable wait. ' +
  'Examples: «Спасибо!» → «Пожалуйста!», «А почему?» → DEFER, "What do you think?" → DEFER. ' +
  'Do not mention the handoff, invent facts, or promise work. Use no markup or emoji.';

type CloudContext = { address?:'formal'|'familiar'; compact?:boolean; closing?:boolean; lastHeard: string; requestWait: () => void };

export async function tryTalkerReply(reply: ReturnType<typeof createTalker>, behavior: VoiceBehaviorContext, user: ChatMessage, turn: Turn, trace: Trace, cloud?: CloudContext) {
  const turnId = turn.id;
  turn.signal.throwIfAborted();
  if (active >= capacity) {
    trace('talker.decision', { turnId, status: 'fallback', reason: 'busy', latencyMs: 0 });
    return;
  }

  const started = performance.now();
  const controller = new AbortController();
  const signal = AbortSignal.any([turn.signal, controller.signal]);
  const timer = setTimeout(() => controller.abort(), budgetMs);
  let onAbort!: () => void;
  const aborted = new Promise<undefined>(resolve => {
    onAbort = () => resolve(undefined);
    signal.addEventListener('abort', onAbort, { once: true });
  });
  let error = false;
  active++;
  trace('talker.start', { turnId });
  try {
    const russian = /\p{Script=Cyrillic}/u.test(user.content);
    const {role,setting,register}=behavior.policy;
    const context = [behavior.instructions, role, setting, 'Register: '+register, russian ? 'Отвечай по-русски.' : 'Reply in English.',
      cloud?.address==='formal'?'Обращайся к собеседнику на «вы».':cloud?.address==='familiar'?'Обращайся к собеседнику на «ты».':'',
      cloud?.compact?'Keep the reply very brief.':'',
      cloud?.closing?'The user may be closing a topic. Briefly acknowledge without praise, new claims, actions, or another question. Return DEFER if more context is needed.':'',
      cloud ? cloudRole : 'Give one short natural sentence, at most ten words. No emoji, markup, invented situation or promises. Say DEFER if unclear.']
      .filter(Boolean).join('\n');
    const messages: ChatMessage[] = [{ role: 'system', content: context }];
    if (cloud?.lastHeard) messages.push({ role: 'assistant', content: cloud.lastHeard.slice(-240) });
    messages.push(user);
    const request = reply(messages, signal).catch(() => { error = true; return undefined; });
    const text = (await Promise.race([request, aborted]))?.trim();
    turn.signal.throwIfAborted();
    const inTime = !signal.aborted && performance.now() - started <= budgetMs;
    if (inTime && cloud && /^defer_wait$/iu.test(text ?? '')) {
      trace('talker.decision', { turnId, status: 'fallback', reason: 'wait_requested', latencyMs: Math.round(performance.now() - started) });
      cloud.requestWait();
      return;
    }
    if (inTime && text
      && !/^defer(?:\b|_)/iu.test(text) && /\p{Script=Cyrillic}/u.test(text) === russian
      && text.length <= 140 && /\p{L}/u.test(text) && !/[\r\n\d\p{Extended_Pictographic}\[\]<>*#`{}()]/u.test(text)) {
      trace('talker.decision', { turnId, status: 'reply', latencyMs: Math.round(performance.now() - started) });
      return { role: 'assistant', content: text };
    }
    const reason = !inTime ? 'timeout' : error ? 'unavailable' : !text ? 'empty'
      : /^defer(?:\b|_)/iu.test(text) ? 'declined'
      : /\p{Script=Cyrillic}/u.test(text) !== russian ? 'wrong_language' : 'invalid_reply';
    trace('talker.decision', { turnId, status: 'fallback', reason, latencyMs: Math.round(performance.now() - started) });
  } finally {
    active--;
    clearTimeout(timer);
    signal.removeEventListener('abort', onAbort);
  }
}

export type TalkerRequest = (turn: Turn) => Promise<VoiceReply | undefined>;
type SpeechGroup = (text: string, delivery?: VoiceDelivery) => void;

export function raceTalkerReply(turn: Turn, talker: TalkerRequest,
  reasoner: (turn: Turn, onGroup: SpeechGroup) => Promise<VoiceReply>, onGroup: SpeechGroup, trace: Trace) {
  const started = performance.now();
  const stopTalker = new AbortController();
  const stopReasoner = new AbortController();
  const talkerTurn = {...turn, signal: AbortSignal.any([turn.signal, stopTalker.signal])};
  const reasonerTurn = {...turn, signal: AbortSignal.any([turn.signal, stopReasoner.signal])};
  let winner: 'talker' | 'reasoner' | undefined;
  const select = (status: NonNullable<typeof winner>) => {
    winner = status;
    (status === 'talker' ? stopReasoner : stopTalker).abort();
    trace('talker.race', {turnId: turn.id, status, latencyMs: Math.round(performance.now()-started)});
  };

  const talkerResult = talker(talkerTurn).then(answer => {
    if(!answer||winner||turn.signal.aborted)return;
    select('talker');
    return answer;
  }, () => {
    if(!talkerTurn.signal.aborted)trace('talker.decision',{turnId:turn.id,status:'fallback',reason:'unavailable'});
  });
  const reasonerResult = reasoner(reasonerTurn, (group, delivery) => {
    reasonerTurn.signal.throwIfAborted();
    if(!winner)select('reasoner');
    onGroup(group, delivery);
  }).then(() => undefined, async error => {
    // A provider error before the first group must not discard a viable Talker.
    if(!turn.signal.aborted&&winner!=='reasoner'){
      const answer=await talkerResult;
      if(answer)return answer;
    }
    throw error;
  });
  return Promise.race([talkerResult.then(answer => answer ?? reasonerResult), reasonerResult]);
}
