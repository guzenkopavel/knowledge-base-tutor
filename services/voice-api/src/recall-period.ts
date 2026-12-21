import type { RecallPeriod } from './memory-client.ts';

const dayMs=86_400_000;
const months=['января','февраля','марта','апреля','мая','июня','июля','августа','сентября','октября','ноября','декабря'];
const relativeDate=/(?<![\p{L}\p{N}])(?:\d{1,2} (?:января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря)(?: \d{4}(?: года)?)?|в \d{4} году|позавчера|вчера|сегодня|послезавтра|завтра|на прошлой неделе|неделю назад|в прошлом году|год назад|\b(?:yesterday|today|last week|a week ago|last year|a year ago)\b)(?![\p{L}\p{N}])/iu;
export const mentionsRecallDate=(text:string)=>relativeDate.test(text);
export const stripRecallDate=(text:string)=>text.replace(relativeDate,' ');

/** Resolve the product's calendar days, including offset changes at midnight. */
export function recallPeriod(question:string,calendar:Intl.DateTimeFormat,now=new Date()):RecallPeriod|undefined{
  const phrase=question.match(relativeDate)?.[0].toLowerCase();
  if(!phrase)return;
  const today=new Date(calendar.format(now)+'T00:00:00.000Z');
  const week=phrase==='на прошлой неделе'||phrase==='last week';
  const daysBack=week?(today.getUTCDay()+6)%7+7:
    phrase==='вчера'||phrase==='yesterday'?1:phrase==='позавчера'?2:phrase==='сегодня'||phrase==='today'?0:
    phrase==='завтра'?-1:phrase==='послезавтра'?-2:7;
  const pastYear=today.getUTCFullYear()-1;
  const lastYear=phrase==='в прошлом году'||phrase==='last year';
  const yearAgo=phrase==='год назад'||phrase==='a year ago';
  let first=lastYear?Date.UTC(pastYear,0,1):yearAgo?Date.UTC(pastYear,today.getUTCMonth(),1):today.getTime()-daysBack*dayMs;
  let end=lastYear?Date.UTC(pastYear+1,0,1):yearAgo?Date.UTC(pastYear,today.getUTCMonth()+1,1):first+(week?7:1)*dayMs;
  const year=phrase.match(/^в (\d{4}) году$/u);
  const day=phrase.match(/^(\d{1,2}) (\p{L}+)(?: (\d{4})(?: года)?)?$/u);
  if(year){
    if(+year[1]<1000||+year[1]>=9999)return;
    first=Date.UTC(+year[1],0,1);
    end=Date.UTC(+year[1]+1,0,1);
  }else if(day){
    const month=months.indexOf(day[2]);
    let y=day[3]?+day[3]:today.getUTCFullYear();
    // With no year, use the most recent past calendar date at the time of speaking.
    if(!day[3]&&Date.UTC(y,month,+day[1])>today.getTime())y--;
    first=Date.UTC(y,month,+day[1]);
    if(y<1000||y>=9999||new Date(first).getUTCMonth()!==month)return;
    end=first+dayMs;
  }
  const boundary=(day:number)=>{
    const date=new Date(day).toISOString().slice(0,10);
    let before=day-2*dayMs,after=day+2*dayMs;
    while(after-before>1){
      const midpoint=Math.floor((after+before)/2);
      if(calendar.format(midpoint)<date)before=midpoint;
      else after=midpoint;
    }
    return new Date(after).toISOString();
  };
  return {from:boundary(first),before:boundary(end)};
}
