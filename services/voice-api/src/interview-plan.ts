import type { InterviewOutcome } from './memory-client.ts';

const months=['января','февраля','марта','апреля','мая','июня','июля','августа','сентября','октября','ноября','декабря'];
const dateWords='(\\d{1,2}) ('+months.join('|')+')(?: (20\\d{2})(?: года)?)?';
const before=new RegExp('^у меня (?:будет |назначено )?собеседование '+dateWords+'[.!]?$', 'iu');
const after=new RegExp('^'+dateWords+' у меня (?:будет |назначено )?собеседование[.!]?$', 'iu');

export function interviewPlanDay(text:string,at:string,calendar:Intl.DateTimeFormat):string|undefined{
  const found=before.exec(text.trim())??after.exec(text.trim());
  if(!found)return;
  const parts=calendar.formatToParts(new Date(at));
  const local=(type:string)=>Number(parts.find(part=>part.type===type)?.value);
  const currentYear=local('year'),month=months.indexOf(found[2].toLowerCase()),day=Number(found[1]);
  const today=Date.UTC(currentYear,local('month')-1,local('day'));
  let year=found[3]?Number(found[3]):currentYear;
  if(!found[3]&&local('month')===12&&month===0)year++;
  const planned=new Date(Date.UTC(year,month,day));
  if(planned.getUTCMonth()!==month||+planned<today||+planned-today>62*86_400_000)return;
  return planned.toISOString().slice(0,10);
}

export const interviewInvitation=/^давай(?:те)? (?:снова )?поговорим о собеседовании[.!?]?$/iu;
export const interviewReminder=/^(?:а )?(?:(?:ты |вы )?помни(?:шь|те)[, ]+)(?:про )?(?:мо[её] )?(?:собеседование|интервью)[?.!]*$/iu;
export const interviewFollowup='Есть новости о собеседовании?';

export function interviewAnswer(outcome:InterviewOutcome|'ambiguous'|'none',decision:boolean){
  if(outcome==='ambiguous')return 'Про какое собеседование речь? Когда оно было?';
  if(outcome==='none')return decision?'Не помню, какое было решение.':'Не помню, чем всё закончилось.';
  if(outcome==='cancelled')return 'Помню, собеседование отменили.';
  if(outcome==='waiting')return 'Помню, собеседование уже прошло, а ответа тогда ещё не было.';
  const experience=outcome==='good'?'хорошо':'плохо';
  const answer=`Помню, собеседование прошло ${experience}.`;
  return decision?answer+' А вот какое решение приняли, я не знаю.':answer;
}

const interviewExperience=/^(?:(?:ты )?помни(?:шь|те)[, ]+|напомни(?:те)?[, ]+)?(?:как (?:(?:у меня|в итоге) )?прошло|чем закончилось|каков итог|какой (?:был )?результат) (?:(?:мо[её]|моего) )?(?:собеседовани[ея]|интервью)(?: (?:вчера|на прошлой неделе|неделю назад|в прошлом году|год назад))?[?.!]*$/iu;
const interviewDecision=/^(?:(?:ты )?помни(?:шь|те)[, ]+|скажи(?:те)?[, ]+)?(?:меня (?:взяли|наняли)|мне предложили работу|(?:какое|есть ли) решение) после (?:моего )?(?:собеседования|интервью)(?: (?:вчера|на прошлой неделе|неделю назад|в прошлом году|год назад))?[?.!]*$/iu;

export function interviewOutcomeQuestion(text:string,modality:'voice'|'text'):'experience'|'decision'|undefined{
  // Speech recognition can turn a spoken question into a sentence with a period.
  if(modality==='text'&&/^(?:меня (?:взяли|наняли)|мне предложили работу) после /iu.test(text)&&!text.includes('?'))
    return;
  return interviewExperience.test(text)?'experience':interviewDecision.test(text)?'decision':undefined;
}
