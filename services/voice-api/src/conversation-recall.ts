import type { RecallPeriod, RecallSource } from './memory-client.ts';
import { mentionsRecallDate, recallPeriod, stripRecallDate } from './recall-period.ts';

export type RecallRequest = Readonly<{
  topic: string;
  literal: boolean;
  mixed: boolean;
  currentFirst: boolean;
  // A date can qualify either the conversation or the event described in it.
  reported?: RecallPeriod;
  occurred?: RecallPeriod;
}>;

export type RecallChoice = Readonly<{
  request: RecallRequest;
  refs: readonly Pick<RecallSource, 'id' | 'revision'>[];
  by: 'date' | 'detail' | 'continuation';
}>;

const literalRequest = /(?:дословно|точными словами|слово в слово|процитируй(?:те)?)/iu;
const reminder = /^(?:а )?(?:(?:ты |вы )?помни(?:шь|те)|напомни(?:те)?|процитируй(?:те)?)[, ]+/iu;
// A day-only lookup has no subject filter. Require a personal question and
// leave unrecognised details (a topic, a person, a clock time) to other routes.
const planDate=/(?<![\p{L}\p{N}])(?:на +)?(сегодня|завтра|послезавтра)(?![\p{L}\p{N}])/u;
const namedDay=/(?<!\p{L})(сегодня|завтра|послезавтра)шний день(?!\p{L})/u;
const planPrompt=/(?<!\p{L})(?:(?:ты |вы )?(?:случайно )?(?:не )?помни(?:шь|те)|напомни(?:те)?|подскажи(?:те)?|скажи(?:те)?)(?!\p{L})/u;
const planRoles={
  owner:/^у-меня$/,
  possessive:/^(?:мой|мои|моим|моему)$/,
  actor:/^(?:я|мне|меня)$/,
  focus:/^(?:что|чего|какие|какой)$/,
  direction:/^куда(?:-то|-нибудь)?$/,
  indefinite:/^что-(?:нибудь|то)$/,
  agenda:/^(?:планы|план|плану|дела|расписание|расписанию|графику|намечено|намечается|запланировано)$/,
  intention:/^(?:(?:за)?планировала?|собирал(?:ся|ась)|хотела?)$/,
  obligation:/^(?:долж(?:ен|на)|надо|нужно)$/,
  activity:/^делать$/,
  motion:/^(?:иду|идти|пойду|еду|ехать|поеду)$/,
  expectation:/^(?:жд[её]т|предстоит)$/,
  general:/^(?:будет|есть)$/,
  past:/^(?:было|были)$/,
  overview:/^(?:как|выглядит)$/,
  confirmation:/^да$/,
  filler:/^(?:а|ну|и|же|там|так|вот|вообще|слушай|слушайте|пожалуйста|по|за)$/,
};
const planVocabulary=Object.entries(planRoles);

export function planDay(text:string,calendar:Intl.DateTimeFormat){
  if(text.length>500)return;
  const question=text.trim().toLowerCase().split(/(?<=[?!.])\s+/u).at(-1)!;
  const normalized=question.replace(namedDay,'$1 расписание');
  const day=normalized.match(planDate);
  if(!day)return;
  const body=normalized.replace(day[0],' ').replace(/[,?!…:.\s]+/gu,' ').trim()
    .replace(/^я (?:что-то )?забыл[а]? /u,'').replace(/(?<!\p{L})у +меня(?!\p{L})/u,'у-меня');
  const prompted=planPrompt.test(body);
  const words=body.replace(planPrompt,' ').trim().split(/ +/u);
  const roles=new Set<string>();
  for(const word of words){
    const role=planVocabulary.find(([,pattern])=>pattern.test(word))?.[0];
    if(!role)return;
    roles.add(role);
  }
  const has=(role:keyof typeof planRoles)=>roles.has(role);
  if(!has('focus')&&!words.includes('куда')&&!prompted&&!question.endsWith('?'))return;
  if(has('overview')&&(!has('agenda')||!words.includes('выглядит')))return;
  // A past tense can refer to an earlier intention for a future date.
  // For today it could instead be a request for something already over.
  if(has('past')&&(day[1]==='сегодня'||!has('indefinite')&&!has('agenda')))return;
  // "Что мне делать?" asks for advice. "Что я собирался делать?" asks for recall.
  if(has('activity')&&!has('intention'))return;
  const personalAgenda=has('agenda')&&(has('owner')||has('possessive'))||
    has('owner')&&(has('focus')||has('indefinite')&&(has('general')||has('past')));
  const personalAction=has('actor')&&(
    has('direction')&&(has('motion')||has('intention')||has('obligation'))||
    has('focus')&&(has('expectation')||has('intention')));
  if(personalAgenda||personalAction)return recallPeriod(day[1],calendar);
}
const reported = /(?:что (?:мы|я) (?:тебе |вам )?(?:обсуждали|решили|сказал[аи]?|рассказывал[аи]?|говорил[аи]?|писал[аи]?)|мои слова)/iu;
const returnToTopic = /^(?:(?:давай(?:те)? )?(?:верн[её]мся к|продолжим (?:разговор )?(?:про|об?))|что там с) /iu;
const outcome = /^(?:как (?:у меня )?прош(?:[её]л|ла|ло|ли)|чем закончил(?:ся|ась|ось|ись)|что (?:в итоге )?(?:стало|было) с) /iu;
const continuation = /^(?:а )?(?:чем (?:же )?(?:это |вс[её] )?закончилось|что (?:было )?(?:дальше|потом|в итоге)|как (?:это |вс[её] )?прошло|какой (?:был )?(?:итог|результат)|дословно|слово в слово|процитируй(?:те)?)[.?!…]*$/iu;
const determiner = /^(?:(?:тот|та|ту|то|те|этот|эту|это|мой|мо[её]|мою|моя|моим|моей|мо[её]м|наш[ауе]?|про|об?|обо) +)+/iu;

const actionQuestion = /^(?:а )?(?:что|кого|кому|куда|откуда|где|как|с кем|у кого|от кого|о ч[её]м|(?:в |на |к |у )?как(?:ой|ая|ое|ие|ую|ого|ому|им|их|ом) (?<object>[\p{L}\p{N}-]+(?: [\p{L}\p{N}-]+){0,3}?))(?: же| именно| там)? (?:я|мы) (?<action>.+)$/iu;
const pastAction = /^(?:(?:там|тогда|уже|не|вс[её][- ]таки|сразу|затем) )*\p{L}*(?:л[аои]?(?:ся|сь)?|[её][сз])(?= |$)/iu;
const nextQuestion = /,? (?:и|а) (?:чем|как|что|какой|каков) /iu;

function topicWords(value:string){
  const words=value.normalize('NFC').replace(/\p{M}/gu,'').replace(/[ -]+/gu,' ').trim();
  return /^\p{L}[\p{L}\p{N} ]{2,79}$/u.test(words)?words:undefined;
}

function actionTopic(body:string){
  const clause=body.match(actionQuestion)?.groups;
  if(!clause||!pastAction.test(clause.action))return;
  // The consequence is a second question. Search for the action it refers to.
  return [clause.object,clause.action.split(nextQuestion,1)[0]].filter(Boolean).join(' ');
}

// Never infer a decision, notification, or reason from the speaker's ignorance.
// Only the last statement counts. A later update can replace the uncertainty.
export function unresolvedOutcome(text:string){
  const last=text.trim().replace(/[.!…]+$/u,'');
  return /(?:^|[ ,])(?:результат|ответ|итог|исход|решение|оценку) (?:я )?(?:(?:пока|ещ[её]) )?(?:не знаю|не узнал[аи]?)$/iu.test(last)||
    /(?:^|[ ,])жду (?:ответа|решения|результат(?:а|ов)?)$/iu.test(last);
}

export function recallRequest(text:string,priorCall:RegExp,calendar:Intl.DateTimeFormat):RecallRequest|undefined{
  const opening=text.split(/(?<=[?!.])\s+/u,1)[0];
  const literal=literalRequest.test(opening);
  const date=recallPeriod(opening,calendar);
  const phrase=stripRecallDate(opening).replace(priorCall,' ').replace(/[?!.…]+$/u,'')
    .replace(/\s+/gu,' ').trim();
  const earlierCall=priorCall.test(opening);
  const prompted=reminder.test(phrase);
  const body=phrase.replace(reminder,'').replace(literalRequest,'').replace(/\s+/gu,' ').trim();
  const aboutReport=reported.test(body);
  const action=date||prompted||earlierCall?actionTopic(body):undefined;
  let subject:string|undefined;
  if(aboutReport||literal){
    subject=body.match(/(?:^| )(?:про|об?|насч[её]т) (.+)$/iu)?.[1];
  }else if(returnToTopic.test(body)){
    subject=body.replace(returnToTopic,'');
  }else if(outcome.test(body)&&(prompted||/(?: у меня | мо[еёяй] | наш[ае]? )/iu.test(body)&&opening.endsWith('?'))){
    subject=body.replace(outcome,'');
  }else if(action){
    subject=action;
  }else if(prompted&&(determiner.test(body)||(
    /^(?:а )?(?:ты |вы )?помни(?:шь|те) /iu.test(phrase)&&
    !/^(?:как|что|где|когда|зачем|кто|кого|куда|какой|какая|какие|почему|чем|меня|это|мне|нас|мы|я|ли|сейчас|только что)(?: |$)/iu.test(body)&&
    body.split(' ').length<=3))){
    subject=body;
  }
  if(!subject)return;
  if(aboutReport&&!literal&&!prompted&&!date&&!earlierCall)return;
  const topic=topicWords(subject.replace(determiner,''));
  if(!topic)return;
  return {topic,literal,mixed:opening!==text,currentFirst:!earlierCall&&!date,
    ...(aboutReport?{reported:date}:{occurred:date})};
}

// Only an explicit topic followed by a statement can update a previous report.
// The opening question on its own is never evidence.
function updateTopic(text:string){
  const [opening,news]=text.trim().split(/(?<=[?!.])\s+/u,2);
  if(!news||!opening.endsWith('?')||!reminder.test(opening)||news.endsWith('?')||
    !/^(?:он|она|оно|они|его|е[её]|их|там|теперь|в итоге) /iu.test(news))return;
  return topicWords(opening.slice(0,-1).replace(reminder,'').replace(determiner,''));
}

export function historyStatement(text:string){
  if(updateTopic(text))return true;
  const opening=text.trim().split(/(?<=[?!.])\s+/u,1)[0];
  return !opening.endsWith('?')&&!reminder.test(opening)&&!reported.test(opening)&&!returnToTopic.test(opening);
}

// Show the model the user's own statements in order, never a synthesized fact.
export function orderedReports(sources:readonly RecallSource[],topic:string){
  if(sources.length<2)return;
  const ordered=[...sources].sort((a,b)=>Date.parse(a.saidAt)-Date.parse(b.saidAt));
  if(updateTopic(ordered[0].text)||Buffer.byteLength(ordered.map(s=>s.text).join(' '),'utf8')>400)return;
  for(let i=1;i<ordered.length;i++){
    const updated=updateTopic(ordered[i].text);
    // The full-text index can return a different grammatical case. Require the
    // update's exact words in the first report or in the requested topic.
    const normalize=(text:string)=>text.toLowerCase().replaceAll('ё','е').replace(/[^\p{L}\p{N}]+/gu,' ').trim();
    if(!updated||(normalize(updated)!==normalize(topic)&&
      !(' '+normalize(ordered[0].text)+' ').includes(' '+normalize(updated)+' '))||
      Date.parse(ordered[i].saidAt)<=Date.parse(ordered[i-1].saidAt))return;
  }
  return ordered;
}

function eventPeriod(source:Pick<RecallSource,'text'|'saidAt'>,calendar:Intl.DateTimeFormat){
  // Multiple time references need interpretation. Do not silently use the first one.
  if(mentionsRecallDate(stripRecallDate(source.text)))return;
  return recallPeriod(source.text,calendar,new Date(source.saidAt));
}

export function sameEventPeriod(source:Pick<RecallSource,'text'|'saidAt'>,period:RecallPeriod,calendar:Intl.DateTimeFormat){
  const event=eventPeriod(source,calendar);
  return !!event&&event.from>=period.from&&event.before<=period.before;
}

export function recallChoice(request:RecallRequest,sources:readonly RecallSource[],calendar:Intl.DateTimeFormat):RecallChoice{
  const dates=sources.map(source=>eventPeriod(source,calendar)?.from);
  const distinctDates=dates.every(Boolean)&&new Set(dates).size===dates.length;
  return {request,refs:sources.map(({id,revision})=>({id,revision})),
    by:distinctDates&&!request.reported&&!request.occurred?'date':'detail'};
}

export function narrowChoice(choice:RecallChoice,reply:string,calendar:Intl.DateTimeFormat){
  if(choice.by==='continuation'){
    if(continuation.test(reply))return {...choice.request,literal:literalRequest.test(reply)};
    return;
  }
  const detail=reply.replace(/[.! ]+$/u,'').trim();
  if(choice.by==='date'){
    const date=detail.replace(/^это было /iu,'');
    if(stripRecallDate(date).trim())return;
    const occurred=recallPeriod(date,calendar);
    if(occurred)return {...choice.request,occurred};
    return;
  }
  if(/^(?:да|нет|ладно|давай(?:те)?|спасибо|забудь|неважно|хватит|стоп|я|мы|теперь)(?: |$)/iu.test(detail))return;
  const qualifier=topicWords(detail.replace(/^(?:про|об?|который|которая|которое) /iu,''));
  if(!qualifier||qualifier.split(' ').length>4)return;
  const topic=topicWords(choice.request.topic+' '+qualifier);
  return topic?{...choice.request,topic}:undefined;
}
