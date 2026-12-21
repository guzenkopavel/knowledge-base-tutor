import {historyStatement, narrowChoice, orderedReports, planDay, recallChoice, recallRequest, sameEventPeriod, unresolvedOutcome, type RecallChoice} from './conversation-recall.ts';
import {socialTurnWithoutFacts} from './talker-reply.ts';
import type { CallMemory,FinalInput } from './call-memory.ts';
import { addressPreference,distinctReports,explicitAddressRequest } from './memory-client.ts';
import { readUserProfile,type ProfileEndpoint,type UserProfileScope } from './profile-client.ts';
import type { ProductAdmission,ProductScope } from './product-access.ts';
import { mentionsRecallDate,recallPeriod,stripRecallDate } from './recall-period.ts';
import { interviewAnswer,interviewFollowup,interviewInvitation,interviewOutcomeQuestion,interviewReminder } from './interview-plan.ts';

type Length='compact'|'balanced'|'detailed';
type Address='formal'|'familiar'|'conflict';
type Projection={endpoint:ProfileEndpoint;scope:UserProfileScope;dictionaryRevision:number};
export type ProductCommand=(input:FinalInput,text:string)=>null|{
  run:(current:()=>boolean)=>Promise<string>;
};
export type ProductSources=Readonly<{
  verifiedAuthor:(input:FinalInput)=>string|null;
  profile?:Projection;
  command?:ProductCommand;
  // The test catalogue receives only a validated product key, never the history.
  catalogue?:{revision:string;lookup:(code:string,signal:AbortSignal)=>Promise<unknown>};
  current:()=>boolean;
  timeoutMs?:number;
  personalProfile?:{preferenceTimeoutMs:number;calendar:Intl.DateTimeFormat};
}>;
export type SourcePolicy=(scope:ProductScope,characterId:string,callId:string)=>ProductSources|null;
export type TurnFacts=Readonly<{
  address?:Address;
  length?:Length;
  price?:Readonly<{code:string;rub:number}>;
  answer?:string;
  degraded?:boolean;
  simple?:boolean;
  recall?:'current'|'quote'|'history';
  related?:string;
  structuredStory?:boolean;
  possibleMatch?:boolean;
  earlierReports?:string[];
  recalledTopic?:string;
  clarificationResolved?:boolean;
  afterQuestion?:boolean;
  memoryQuestion?:'clarification'|'initiative';
}>;
type StoryRead=Awaited<ReturnType<NonNullable<CallMemory['story']>>>;
const storyInvitation=/^(?:давай(?:те)? (?:снова )?(?:поговорим|верн[её]мся) (?:о |об |к |ко )|хочу поговорить (?:о |об ))([\p{L}\p{N}][\p{L}\p{N} -]{1,78})[.!?]?$/iu;

function storyContext(read:StoryRead):string|undefined{
  if(read.status!=='one'||read.stories.length!==1)return;
  const story=read.stories[0];
  const properties={participation:'участие',impression:'впечатление',expected_result:'ожидание',
    result_received:'получение ответа',result:'результат',schedule:'срок',cancelled:'отмена'} as const;
  // Current outcomes take precedence over earlier uncertainty in the small speech budget.
  const order=['cancelled','result','result_received','impression','participation','schedule','expected_result'];
  const resolved=story.facts.some(f=>f.property==='result'||f.property==='cancelled');
  const selected=story.facts.filter(f=>f.property!=='initiative'&&
    !(resolved&&(f.property==='expected_result'||f.property==='result_received')))
    .sort((a,b)=>order.indexOf(a.property)-order.indexOf(b.property)).slice(0,3);
  const claims=selected.flatMap(fact=>fact.property==='initiative'?[]:[properties[fact.property]+': '+
    (fact.property==='schedule'&&fact.value==='moved'?'перенесли, новый срок неизвестен':fact.value)]);
  if(!claims.length)return;
  let summary=story.title;
  for(const claim of claims){
    const next=summary+'. '+claim;
    if(Buffer.byteLength(next,'utf8')>320)break;
    summary=next;
  }
  // An oversized claim must not cause a fallback to an obsolete raw statement.
  return summary;
}

type Snapshot={current:()=>boolean;dispose?:()=>void;address?:Address;length?:Length;price?:TurnFacts['price'];value?:string};
export type ChooseRecallTopic=(question:string,signal:AbortSignal)=>Promise<string|undefined>;
export type ReadTurn=((input:FinalInput,text:string,signal:AbortSignal,chooseTopic?:ChooseRecallTopic,
  historyTrimmed?:boolean)=>Promise<TurnFacts>)&{
  verified?:(input:FinalInput)=>boolean;
  questionDelivered?:(turnId:number)=>void;
  answerDelivered?:(turnId:number)=>void;
  clearClarification?:()=>void;
};

const unavailable='Сейчас не могу проверить эти сведения. Уточните, пожалуйста.';
const greeting=/^(?:привет|здравствуй(?:те)?|добрый (?:день|вечер)|hi|hello|hey)[.! ]*$/iu;
const recallQuestion=/(?:(?<!\p{L})(?:помнишь|помните|напомни(?:те)?)(?!\p{L})|что (?:мы|я) (?:(?:тебе|вам) )?(?:обсуждали|говорил|рассказывал|сказал|решили|планировали)|как (?:мы договорились|ты ко мне обращаешься)|\b(?:remember|remind me|what did (?:i|we) (?:say|discuss|talk|tell)))/iu;
const priorCall=/(?:в прошл(?:ый раз|ом (?:разговоре|звонке|чате))|в предыдущем (?:звонке|разговоре)|из (?:прошлого|предыдущего) (?:разговора|звонка)|вчера|на прошлой неделе|\b(?:last (?:time|call|week)|previous (?:call|conversation)|yesterday)\b)/iu;
const addressQuestion=/(?:ко мне обраща|обраща\p{L}* ко мне|как мы договорились обращаться(?! с )|на [«"]?(?:вы|ты)(?!\p{L})|how (?:you |to )?address me)/iu;
const visitQuestion=/^(?:а )?(?:(?:(?:ты |вы )?помни(?:шь|те)|напомни(?:те)?)[, ]+)?(куда|к кому) я (ходил[а]?)[?.! ]*$/iu;
const visitStatement=/^(?:(?:недавно )?(?:я )?|я недавно )(ходила?) ((?:к|ко|в|во|на) \p{L}[\p{L}\p{M} -]{1,80})[.!]?$/iu;
const visitOutcome=/(?:[,.] | и )(?:вс[её] )?прошло (?:хорошо|нормально|плохо)[.!]?$/iu;
const clarificationTtlMs=180_000;

function visitDetails(source:string){
  const statement=source.trim().split(/[.!] (?:Я )?(?:[Жж]ду |[Пп]ока не знаю|[Мм]ожешь спросить)/u,1)[0];
  const visit=stripRecallDate(statement.replace(visitOutcome,'')).replace(/\s+/gu,' ').trim();
  // A second action is not part of a destination. Keep compound destinations intact.
  return visitStatement.exec(visit.split(/(?:,? и |, )(?:обсуждал|говорил|спрашивал|узнал|забрал|получил|рассматривал)а? /iu,1)[0]);
}

const unsafeDestination=/(?:^| )(?:я|мне|меня|мой|мо[её]\p{L}*|мои\p{L}*|моя|мы|нас|нам|наш\p{L}*|и|но|или|а)(?: |$)/iu;

function visitAnswer(source:string,address?:Address){
  const found=visitDetails(source);
  if(!found)return;
  const destination=found[2].trim();
  // Keep the speaker's own wording when changing person would change the meaning.
  if(unsafeDestination.test(destination))
    return 'Помню эти слова. «'+source+'»';
  if(address==='formal')return 'Помню, вы ходили '+destination+'.';
  if(address==='familiar')return 'Помню, ты '+found[1].toLowerCase()+' '+destination+'.';
  return 'Да, помню. '+destination[0].toUpperCase()+destination.slice(1)+'.';
}

function personalRecallAnswer(question:string,source:string){
  const literal=/(?:дословно|точными словами|процитируй)/iu.test(question);
  if(!literal&&/^мы (?:решили|договорились|планировали) /iu.test(source))return source;
  return 'Помню фразу «'+source+'»';
}
const namedContinuation=/^(\p{Lu}\p{Ll}{2,23}) (?:вс[её][- ]таки|в итоге|наконец-то)\s+\p{Ll}/u;
function pastTopic(question:string){
  const words=question.replace(priorCall,' ').replace(/[?.!,…]+$/u,'').replace(/\s+/gu,' ').trim();
  if(/(?:о ч[её]м|about what)(?!\p{L})/iu.test(words))return;
  return words.match(/(?:^|\s)(?:про|об?|about)\s+(\p{L}[\p{L}\p{N} ]{2,79})$/iu)?.[1];
}
const catalogue=/^(?:сколько стоит|цена|price(?: of)?)\s+([a-z0-9-]{1,32})[.?! ]*$/iu;
const personalQuestions=[
  {pattern:/^(?:как меня зовут|какое у меня имя|как мо[её] имя)$/iu,field:'human.name'},
  {pattern:/^(?:где я родил(?:ся|ась)|в каком городе я родил(?:ся|ась)|какое у меня место рождения)$/iu,
    field:'human.birthplace'},
  {pattern:/^(?:где я (?:сейчас )?живу|в каком городе я (?:сейчас )?живу|где я живу сейчас)$/iu,
    field:'human.current_city'},
] as const;
function profileQuestion(question:string){
  const phrase=question.replace(/^(?:ты |вы )?помни(?:шь|те)[, ]+/iu,'').replace(/[?!., ]+$/u,'');
  return personalQuestions.find(entry=>entry.pattern.test(phrase));
}

function deadline<T>(task:Promise<T>,signal:AbortSignal):Promise<T>{
  return new Promise((resolve,reject)=>{
    const cancel=()=>reject(new Error('Context deadline'));
    if(signal.aborted)cancel();
    else signal.addEventListener('abort',cancel,{once:true});
    task.then(resolve,reject).finally(()=>signal.removeEventListener('abort',cancel));
  });
}

/** Only trusted code chooses sources. Each one has to attest the current contact separately. */
export function bindProductTurn(admission:ProductAdmission,characterId:string,callId:string,
  memory?:CallMemory,policy?:SourcePolicy):ReadTurn|undefined{
  const {scope}=admission;
  const sources=policy?.(scope,characterId,callId);
  if(!memory?.preferences&&!sources)return;
  const timeout=sources?.timeoutMs??350;
  if(!Number.isInteger(timeout)||timeout<1||timeout>1500)throw new Error('Invalid source deadline');
  const profile=sources?.profile;
  if(profile&&(profile.scope.characterId!==characterId||profile.scope.sceneId!==null||
    profile.scope.audience!=='private'||profile.scope.channelId!==scope.channelId))
    throw new Error('Profile scope mismatch');
  type Clarification={turnId:number}&({kind:'visit';topic:string;aboutPerson:boolean;includeCurrent:boolean}|{kind:'topic';choice:RecallChoice});
  let proposed:Clarification|undefined;
  let upcoming:(NonNullable<typeof proposed>&{until:number})|undefined;
  const read:ReadTurn=async(input,text,signal,chooseTopic,historyTrimmed)=>{
    const question=text.trim();
    const previous=upcoming&&upcoming.until>Date.now()?upcoming:undefined;
    proposed=upcoming=undefined;
    const when=previous?.kind==='visit'?question.replace(/^это было /iu,'').replace(/[.!? ]+$/u,''):'';
    const date=!!when&&mentionsRecallDate(when)&&!stripRecallDate(when).trim()?when:undefined;
    const code=question.match(catalogue)?.[1]?.toUpperCase();
    const recall=recallQuestion.test(question);
    const personal=sources?.personalProfile;
    const profileFact=personal&&profileQuestion(question);
    if(personal&&(recall||date||/^(?:куда|к кому) я ходил/iu.test(question))&&mentionsRecallDate(question)&&
        (!recallPeriod(question,personal.calendar)||mentionsRecallDate(stripRecallDate(question))))
      return {recall:'quote',answer:'О какой дате речь?'};
    const addressRecall=recall&&addressQuestion.test(question);
    const past=addressRecall||recall&&(priorCall.test(question)||personal&&mentionsRecallDate(question));
    if(greeting.test(question))return {simple:true};
    if(/^(?:ты )?(?:запомнила|сохранила)(?: это)?\??$/iu.test(question))
      return {answer:'У меня нет подтверждения сохранения.'};
    const verified=!!scope.subjectId&&scope.audience.length===1&&scope.audience[0]===scope.recipientId&&input.speaker!=='guest'&&input.speaker!=='unknown';
    const allowed=()=>verified&&read.verified?.(input);
    // Match commands only on the accepted input of a verified principal.
    // The selector is pure. Its run callback checks generation rights again before dispatch.
    const command=sources?.command&&!signal.aborted&&!admission.signal.aborted&&admission.current()&&
      scope.expiresAt>Date.now()&&allowed()?sources.command(Object.freeze({...input}),question):null;
    if(command){
      const auth=()=>admission.current()&&!admission.signal.aborted&&scope.expiresAt>Date.now()&&
        scope.actions.includes('generation')&&!!allowed();
      const limit=AbortSignal.any([signal,admission.signal,AbortSignal.timeout(timeout)]);
      if(!auth()||limit.aborted)return {answer:'Нет доступа к этому заданию.'};
      try{
        const result=await deadline(command.run(()=>auth()&&!limit.aborted),limit);
        if(auth()&&!limit.aborted&&typeof result==='string'&&result.length>0&&result.length<=500)return {answer:result};
      }catch{/* An uncertain start must never be reported as a successful run. */}
      return {degraded:true,answer:'Состояние задания не подтверждено. Можно проверить статус.'};
    }
    const described=(period:NonNullable<ReturnType<typeof recallPeriod>>)=>({
      start:period.from,before:period.before,zone:personal!.calendar.resolvedOptions().timeZone,
    });
    const planned=personal&&memory?.story&&planDay(question,personal.calendar);
    if(planned&&memory?.story){
      const oneTime={recall:'quote' as const};
      const failed={...oneTime,degraded:true,answer:'Сейчас не получается вспомнить твои планы. Напомнишь?'};
      if(!allowed()||signal.aborted||admission.signal.aborted)return {...failed,answer:unavailable};
      const limit=AbortSignal.any([signal,admission.signal,AbortSignal.timeout(timeout)]);
      try{
        const story=await deadline(memory.story(input,{scheduled:described(planned)},limit),limit);
        try{
          if(limit.aborted||!story.current()||!allowed())return {...failed,answer:unavailable};
          if(story.status==='none')return {...oneTime,answer:'Не могу точно вспомнить. Дашь подсказку?'};
          if(story.status==='many')return {...oneTime,answer:'Помню несколько планов. Про какой спрашиваешь?'};
          if(story.status!=='one'||story.stories.length!==1)return failed;
          const event=story.stories[0];
          if(!event.facts.some(f=>f.property==='schedule')||
            event.facts.some(f=>['cancelled','participation','result'].includes(f.property)))return failed;
          return {...oneTime,structuredStory:true,related:'План на запрошенный день: '+event.title};
        }finally{story.dispose();}
      }catch{return failed;}
    }
    const storyTopic=personal&&memory?.askStory?storyInvitation.exec(question)?.[1]?.trim():undefined;
    const invitation=!storyTopic&&personal&&memory?.interviewOutcome&&interviewInvitation.test(question);
    const reminder=personal&&memory?.interviewOutcome&&interviewReminder.test(question);
    const interviewQuestion=personal&&memory?.interviewOutcome&&interviewOutcomeQuestion(question,input.modality);
    if(personal&&(interviewQuestion||invitation||reminder)&&memory?.interviewOutcome){
      const oneTime={recall:'quote' as const};
      const limit=AbortSignal.any([signal,admission.signal,AbortSignal.timeout(timeout)]);
      if(!allowed())return {...oneTime,degraded:true,answer:unavailable};
      try{
        let knownPlan=false;
        const result=await deadline(memory.interviewOutcome(input,limit,recallPeriod(question,personal.calendar)),limit);
        try{
          if(!result.current()||limit.aborted||!admission.current()||!allowed())
            return {...oneTime,degraded:true,answer:unavailable};
          if(result.outcome==='partial')return {...oneTime,degraded:true,answer:unavailable};
          knownPlan=result.outcome==='unknown';
          if((result.outcome!=='none'&&!knownPlan)||interviewQuestion)
            return {...oneTime,answer:interviewAnswer(result.outcome==='unknown'?'none':result.outcome,
              interviewQuestion==='decision')};
        }finally{result.dispose();}
        // Only a reserved question may start a new exchange and attach the next reply.
        if(memory.followup&&await deadline(memory.followup(input,limit),limit)){
          if(limit.aborted||!admission.current()||!allowed())return {...oneTime,degraded:true,answer:unavailable};
          return {answer:interviewFollowup,memoryQuestion:'initiative'};
        }
        if(reminder&&knownPlan)return {...oneTime,answer:'Помню, было запланировано собеседование. Чем закончилось, не знаю.'};
        if(reminder)return {...oneTime,answer:'Не уверена, о каком собеседовании речь.'};
        return {answer:'Конечно. Что хочется обсудить?'};
      }catch{return {...oneTime,degraded:true,answer:unavailable};}
    }
    const visit=personal&&memory?.recallRelated?visitQuestion.exec(
      stripRecallDate(question).replace(priorCall,' ').replace(/\s+/gu,' ').trim()):null;
    const visitPending=date&&previous?.kind==='visit'?previous:undefined;
    const visitTopic=visit?.[2]??visitPending?.topic;
    if(personal&&visitTopic&&memory?.recallRelated){
      const oneTime={recall:'quote' as const};
      if(!allowed())return {...oneTime,degraded:true,answer:unavailable};
      const limit=AbortSignal.any([signal,admission.signal,AbortSignal.timeout(timeout)]);
      const aboutPerson=visit?visit[1].toLowerCase()==='к кому':visitPending?.aboutPerson??false;
      const eventPeriod=recallPeriod(date??question,personal.calendar);
      const visitType:'person'|'any'=aboutPerson?'person':'any';
      const accepts=(text:string,saidAt:string)=>{
        const detail=visitDetails(text);
        if(!detail||aboutPerson&&!/^ко? /iu.test(detail[2]))return false;
        if(!eventPeriod)return true;
        return sameEventPeriod({text,saidAt},eventPeriod,personal.calendar);
      };
      const includeCurrent=visitPending?.includeCurrent??!past;
      const reads=includeCurrent&&memory.recallCurrent?[memory.recallCurrent,memory.recallRelated]:[memory.recallRelated];
      const stopAddress=new AbortController();
      const addressSignal=AbortSignal.any([limit,stopAddress.signal]);
      let preference:Snapshot|undefined;
      // Use the preference only if it is ready by the time the visit is known.
      void memory.preferences?.(input,addressSignal).then(value=>{
        if(addressSignal.aborted)value.dispose();
        else preference=value;
      },()=>{});
      try{
        for(const lookup of reads){
          const result=await deadline(lookup(input,visitTopic,limit,undefined,accepts,
            {visit:visitType,...(eventPeriod&&{described:described(eventPeriod)})}),limit);
          try{
            if(limit.aborted||!result.current()||!admission.current()||!allowed())
              return {...oneTime,degraded:true,answer:unavailable};
            if(result.ambiguous){
              if(eventPeriod)return {...oneTime,answer:aboutPerson?'О ком именно речь?':'О каком месте речь?'};
              proposed={kind:'visit',turnId:input.turnId,topic:visitTopic,aboutPerson,includeCurrent};
              return {...oneTime,answer:'А когда это было?',memoryQuestion:'clarification'};
            }
            const answer=result.text&&visitAnswer(result.text,preference?.current()?preference.address:undefined);
            if(answer)return {...oneTime,answer};
          }finally{result.dispose();}
        }
        // A report in the requested period is a lead, never proof of the event date.
        if(eventPeriod&&memory.story&&!limit.aborted&&allowed()){
          const lead=await deadline(memory.recallRelated(input,visitTopic,limit,eventPeriod,text=>{
            const detail=visitDetails(text);
            return !!detail&&!mentionsRecallDate(text)&&(!aboutPerson||/^ко? /iu.test(detail[2]));
          },{visit:visitType}),limit);
          try{
            if(!lead.current()||limit.aborted||!admission.current()||!allowed())return {...oneTime,degraded:true,answer:unavailable};
            const destination=lead.text&&!lead.ambiguous&&visitDetails(lead.text)?.[2];
            if(destination&&!unsafeDestination.test(destination))return {...oneTime,answer:'Может, '+destination+'?'};
          }finally{lead.dispose();}
        }
        return {...oneTime,answer:eventPeriod?'Не могу точно вспомнить, куда.':'Не могу вспомнить. А куда?'};
      }catch{return {...oneTime,degraded:true,answer:unavailable};}
      finally{stopAddress.abort();preference?.dispose?.();}
    }
    const direct=!storyTopic&&personal&&memory?.recallRelated&&!addressRecall&&!profileFact&&!code?
      recallRequest(question,priorCall,personal.calendar):undefined;
    if(!direct&&personal&&historyTrimmed&&recall&&!past&&!addressRecall&&!profileFact&&memory?.recallCurrent&&allowed()){
      const topic=pastTopic(question);
      if(topic){
        const limit=AbortSignal.any([signal,admission.signal,AbortSignal.timeout(timeout)]);
        try{
          const result=await deadline(memory.recallCurrent(input,topic,limit),limit);
          try{
            if(result.text&&result.current()&&!limit.aborted&&admission.current()&&allowed())
              return {answer:personalRecallAnswer(question,result.text),recall:'quote'};
          }finally{result.dispose();}
        }catch{/* The recent local conversation remains available if the earlier source cannot be reopened. */}
      }
    }
    if(personal&&memory?.recallRelated&&!addressRecall&&!profileFact&&!code){
      const choice=!direct&&previous?.kind==='topic'?previous.choice:undefined;
      const request=direct??(choice&&narrowChoice(choice,question,personal.calendar));
      if(request){
        const {topic,literal,mixed,reported,occurred}=request;
        const unavailableResult:TurnFacts=mixed?{recall:'history',degraded:true}:
          {recall:'quote',degraded:true,answer:unavailable};
        if(!allowed()||signal.aborted||admission.signal.aborted)return unavailableResult;
        const hybrid=mixed||choice||literal?undefined:memory.recallHybrid;
        const limit=AbortSignal.any([signal,admission.signal,AbortSignal.timeout(hybrid?Math.max(timeout,700):timeout)]);
        const lexicalLimit=hybrid?AbortSignal.any([limit,AbortSignal.timeout(timeout)]):limit;
        const addressStop=new AbortController();
        const addressSignal=AbortSignal.any([limit,addressStop.signal]);
        let preference:Snapshot|undefined;
        void memory.preferences?.(input,addressSignal).then(value=>{
          if(addressSignal.aborted)value.dispose();
          else preference=value;
        },()=>{});
        try{
          const find=async(lookup:NonNullable<CallMemory['recallRelated']>,stop:AbortSignal)=>{
            const result=await deadline(lookup(input,topic,stop,reported,historyStatement,
              occurred?{described:described(occurred)}:undefined),stop);
            try{
              if(stop.aborted||!result.current()||!allowed())throw new Error('History changed');
              const sources=result.sources?.filter(source=>!occurred||sameEventPeriod(source,occurred,personal.calendar));
              const ambiguous=result.incomplete||(sources?distinctReports(sources):result.ambiguous);
              const text=sources?sources[0]?.text:result.text;
              return {text,ambiguous,sources,incomplete:result.incomplete};
            }finally{result.dispose();}
          };
          const current=request.currentFirst&&memory.recallCurrent?
            await find(memory.recallCurrent,lexicalLimit):undefined;
          const inCall=current&&(current.text||current.ambiguous)?current:undefined;
          if(memory.story&&!mixed&&!literal&&!reported&&!occurred&&!choice&&!inCall){
            try{
              const story=await deadline(memory.story(input,topic,lexicalLimit),lexicalLimit);
              try{
                if(!story.current()||!allowed())return unavailableResult;
                const context=storyContext(story);
                if(context)return {recall:'quote',related:context,address:preference?.current()?preference.address:undefined,
                  structuredStory:true};
                if(story.status==='many')return {recall:'quote',answer:'О каком именно событии речь?'};
                if(story.status==='partial')return unavailableResult;
              }finally{story.dispose();}
            }catch{return unavailableResult;}
          }
          if(choice?.request.currentFirst&&!inCall)return unavailableResult;
          const selected={...request,currentFirst:!!inCall};
          let result=inCall??await find(memory.recallRelated,lexicalLimit);
          let similar=false;
          if(!result.text&&!result.ambiguous&&hybrid){
            try{
              result=await find(hybrid,limit);
              similar=!!result.text;
            }catch{/* Similarity is optional. */}
          }
          if(signal.aborted||admission.signal.aborted||!admission.current()||!allowed())return unavailableResult;
          const address=preference?.current()?preference.address:undefined;
          const {sources}=result;
          if(choice&&((!sources?.length&&choice.by!=='detail')||
            choice.by==='continuation'&&sources?.length!==choice.refs.length||
            sources?.some(source=>!choice.refs.some(ref=>ref.id===source.id&&ref.revision===source.revision))))
            return unavailableResult;
          const reports=sources&&!similar&&!result.incomplete?orderedReports(sources,topic):undefined;
          const text=reports?.at(-1)?.text??result.text;
          const ambiguous=result.ambiguous&&!reports;
          if(mixed&&(!text||ambiguous))return {recall:'history',address};
          if(ambiguous){
            if(!choice&&!similar&&!result.incomplete&&sources&&sources.length>1){
              const selection=recallChoice(selected,sources,personal.calendar);
              proposed={kind:'topic',turnId:input.turnId,choice:selection};
              return {recall:'quote',memoryQuestion:'clarification',answer:selection.by==='date'?
                'А когда это было?':'Что именно? Можно одну деталь?'};
            }
            return {recall:'quote',answer:'Есть несколько вариантов. О чём именно речь?'};
          }
          if(text){
            if(similar){
              // A semantic lead can only prompt a question. Never quote a weak
              // match as fact, or let this exchange create a new source.
              if(memory.story){
                if(Buffer.byteLength(text,'utf8')>400)return {recall:'quote',answer:'О чём именно речь?'};
                return {recall:'quote',related:text,address,possibleMatch:true};
              }
              return {recall:'quote',answer:'Может, речь об этом? «'+text+'»'};
            }
            if(literal&&!mixed)return {recall:'quote',answer:reports?
              reports.map(report=>'«'+report.text+'»').join(' '):'«'+text+'»'};
            if(choice?.by==='continuation'&&unresolvedOutcome(text))
              return {recall:'quote',answer:'А вот чем всё закончилось, я пока не знаю.'};
            if(Buffer.byteLength(text,'utf8')<=400){
              if(!mixed&&sources&&(reports||sources.length===1))
                proposed={kind:'topic',turnId:input.turnId,choice:{request:selected,by:'continuation',
                  refs:sources.map(({id,revision})=>({id,revision}))}};
              return {recall:mixed?'history':'quote',related:text,address,recalledTopic:topic,
                earlierReports:reports?.slice(0,-1).map(s=>s.text),
                clarificationResolved:!!choice&&choice.by!=='continuation'};
            }
            if(!mixed)return {recall:'quote',answer:personalRecallAnswer(question,text)};
            return {recall:'history',address};
          }
          if(choice?.by!=='detail')
            return {recall:'quote',answer:'Не могу вспомнить. А о чём именно шла речь?'};
          // A short, unrelated statement after a clarification is a new turn.
        }catch{return unavailableResult;}
        finally{addressStop.abort();preference?.dispose?.();}
      }
    }
    if(past&&!addressRecall){
      const oneTime=personal?{recall:'quote' as const}:{};
      if(!verified||!memory?.recall||sources&&!allowed())return {...oneTime,degraded:true,answer:unavailable};
      const period=personal?recallPeriod(question,personal.calendar):undefined;
      let topic=pastTopic(period?stripRecallDate(question):question);
      const canChoose=personal&&!topic&&chooseTopic&&question.length<=500;
      const similar=personal?memory.recallSimilar:undefined;
      const limit=AbortSignal.any([signal,admission.signal,AbortSignal.timeout(canChoose?1200:similar?700:timeout)]);
      const valid=()=>!limit.aborted&&admission.current()&&scope.expiresAt>Date.now()&&(!sources||allowed());
      try{
        if(canChoose&&!limit.aborted)topic=await deadline(chooseTopic(question,limit),limit);
        if(!topic||!/^\p{L}[\p{L}\p{N} ]{2,79}$/u.test(topic))
          return {...oneTime,answer:'Уточните, о какой теме из прошлого разговора вы спрашиваете?'};
        if(!valid())return {...oneTime,degraded:true,answer:unavailable};
        const exactLimit=similar&&!canChoose?AbortSignal.any([limit,AbortSignal.timeout(timeout)]):limit;
        const accepts=personal?historyStatement:undefined;
        const result=await deadline(memory.recall(input,topic,exactLimit,period,accepts),exactLimit);
        try{
          if(!valid()||!result.current())return {...oneTime,degraded:true,answer:unavailable};
          if(result.text)return {answer:personal?personalRecallAnswer(question,result.text):
            'В прошлом разговоре прозвучало «'+result.text+'»',recall:'quote'};
        }finally{result.dispose();}
        if(similar){
          try{
            const candidate=await deadline(similar(input,topic,limit,period,accepts),limit);
            try{
              if(valid()&&candidate.current()&&candidate.text)
                return {...oneTime,answer:'Может, речь об этом? «'+candidate.text+'»'};
            }finally{candidate.dispose();}
          }catch{/* The exact search already finished; similarity is optional. */}
        }
        if(!admission.current()||signal.aborted||sources&&!allowed())return {...oneTime,degraded:true,answer:unavailable};
        return {...oneTime,answer:personal?'Не могу вспомнить. А о чём именно шла речь?':
          'Не нашла подтверждённой реплики по этой теме. Напомните подробности?'};
      }catch{/* Never fall through to a model for unavailable past conversations. */}
      return {...oneTime,degraded:true,answer:unavailable};
    }
    if(profileFact&&(!profile||!memory?.profileLease||!allowed()))return {recall:'quote',degraded:true,answer:unavailable};
    if(!code&&!recall&&!profileFact&&socialTurnWithoutFacts(question))return {simple:true};
    const explicit=explicitAddressRequest(text);
    if(!memory?.preferences&&!profile&&!code&&!recall&&!explicit)return {simple:true};
    const readBudget=personal&&!code&&!recall&&!profileFact?Math.min(timeout,personal.preferenceTimeoutMs):timeout;
    const stopped=AbortSignal.any([signal,admission.signal,AbortSignal.timeout(readBudget)]);
    let degraded=false;
    const fetchOne=async(task:()=>Promise<Snapshot>)=>{
      try{
        stopped.throwIfAborted();
        return await deadline(task(),stopped);
      }catch{degraded=true;return undefined;}
    };
    const pairRead=verified&&!explicit&&!profileFact&&memory?.preferences?fetchOne(()=>memory.preferences!(input,stopped)):undefined;
    // A named invitation asks to return to a specific subject. Prepare its
    // answer in parallel with preferences, inside the existing turn budget.
    // Unsolicited memory and ordinary conversation never wait here.
    const questionSignal=storyTopic&&pairRead&&allowed()?
      AbortSignal.any([stopped,AbortSignal.timeout(150)]):undefined;
    const questionRead=questionSignal?deadline(memory!.askStory!(input,storyTopic!,questionSignal),questionSignal)
      .then(answer=>questionSignal.aborted?undefined:answer,()=>undefined):undefined;
    const optionalProfile=personal&&pairRead&&!code&&!recall&&!profileFact;
    const optionalAbort=optionalProfile?new AbortController():undefined;
    const profileSignal=optionalAbort?AbortSignal.any([stopped,optionalAbort.signal]):stopped;
    const relatedTopic=personal&&pairRead&&!code&&!recall&&!profileFact&&allowed()?storyTopic??question.match(namedContinuation)?.[1]:undefined;
    const relatedAbort=relatedTopic&&(memory?.recallRelated||memory?.story)?new AbortController():undefined;
    type Related=Awaited<ReturnType<NonNullable<CallMemory['recallRelated']>>>;
    let readyRelated:Related|undefined;
    let readyStory:StoryRead|undefined;
    if(relatedAbort){
      const relatedSignal=AbortSignal.any([stopped,relatedAbort.signal]);
      if(memory?.story)void memory.story(input,relatedTopic!,relatedSignal).then(result=>{
        if(relatedSignal.aborted)result.dispose();
        else readyStory=result;
      },()=>{});
      else void memory!.recallRelated!(input,relatedTopic!,relatedSignal).then(result=>{
        if(relatedSignal.aborted)result.dispose();
        else readyRelated=result;
      },()=>{});
    }
    const sharedRead=verified&&!explicit&&profile?fetchOne(async()=>{
      if(!allowed())throw new Error();
      const fields=personal?(profileFact?[profileFact.field]:['human.address','human.length']):undefined;
      const lease=profileFact?await memory!.profileLease!(input,profileSignal):undefined;
      try{
        const data=await readUserProfile(profile.endpoint,admission,profile.scope,undefined,lease?.signal??profileSignal,fields);
        if(data.dictionaryRevision!==profile.dictionaryRevision||data.hasMore)throw new Error();
        const sizes=new Set(data.features.filter(f=>f.field==='human.length'&&f.use==='apply_silently').map(f=>f.value));
        const [size]=sizes;
        const length:Length|undefined=sizes.size===1&&(size==='compact'||size==='balanced'||size==='detailed')?size:undefined;
        const values=new Set(profileFact?data.features.filter(f=>f.field===profileFact.field&&f.use==='on_request'&&
          f.kind==='stated_fact').map(f=>f.value):[]);
        const [value]=values;
        return {address:addressPreference(data.features.map(f=>({...f,field:f.field==='human.address'?'address':f.field}))),length,
          value:values.size===1&&typeof value==='string'&&value.trim()===value&&value.length<=80&&
            /^[\p{L}\p{M}][\p{L}\p{M} .’'()-]*$/u.test(value)?value:undefined,
          dispose:lease?.dispose,current:()=>!!sources?.current()&&Date.parse(data.expiresAt)>Date.now()&&(!lease||lease.current())};
      }catch(error){lease?.dispose();throw error;}
    }):undefined;
    let readyProfile:Snapshot|undefined;
    if(optionalProfile)void sharedRead?.then(result=>{readyProfile=result;});
    const [pair,sharedBlocking,preparedQuestion,product]=await Promise.all([
      pairRead,optionalProfile?undefined:sharedRead,
      questionRead,
      code&&sources?.catalogue?fetchOne(async()=>{
        if(!allowed())throw new Error();
        const catalogue=sources.catalogue!,revision=catalogue.revision;
        const item=await catalogue.lookup(code,stopped) as Record<string,unknown>;
        if(!item||item.code!==code||item.revision!==revision||typeof item.rub!=='number'||
          !Number.isSafeInteger(item.rub)||item.rub<0||typeof item.until!=='number'||!Number.isFinite(item.until))throw new Error();
        const until=item.until;
        return {price:{code,rub:item.rub},current:()=>sources.current()&&revision===catalogue.revision&&until>Date.now()};
      }):undefined,
    ]);
    const shared=optionalProfile?readyProfile:sharedBlocking;
    if(!shared)optionalAbort?.abort();
    const related=readyRelated;
    if(!related&&!readyStory)relatedAbort?.abort();
    try{
      if(stopped.aborted||!admission.current()||scope.expiresAt<=Date.now())
        return {degraded:true,...(profileFact&&{recall:'quote' as const}),...(code||past||profileFact?{answer:unavailable}:{})};
      const pairValid=pair?.current();
      if(pair&&!pairValid)degraded=true;
      // An unavailable or forbidden pair is not permission to replace it with a general profile.
      const share=(profileFact||!memory?.preferences||pairValid)&&shared?.current()?shared:undefined;
      if(profileFact)return share?.value?{answer:(recall?'Помню. ':'')+share.value+'.',recall:'quote'}:
        {recall:'quote',degraded,answer:share?'Точно не помню.':unavailable};
      const address=explicit??(pairValid?pair?.address:undefined)??share?.address;
      if(address==='conflict')return {answer:'Как лучше к вам обращаться?'};
      const price=product?.current()?product.price:undefined;
      if(preparedQuestion&&pairValid&&allowed())return {address,answer:preparedQuestion,memoryQuestion:'initiative'};
      if(code&&!price)return {address,degraded:true,answer:unavailable};
      if(past){
        const known=pairValid&&pair?.address;
        return {address,degraded,answer:known?(pair?.address==='formal'?'Мы договорились обращаться на «вы».':
          'Мы договорились обращаться на «ты».'):unavailable};
      }
      const structured=readyStory?.current()&&allowed()?storyContext(readyStory):undefined;
      const context=structured??(related?.current()&&allowed()?related.text:undefined);
      return {address,price,length:share?.length,degraded,...(recall&&{recall:'current' as const}),
        ...(context&&{related:context}),...(structured&&{structuredStory:true})};
    }finally{pair?.dispose?.();shared?.dispose?.();related?.dispose();readyStory?.dispose();}
  };
  if(sources)read.verified=input=>!!scope.subjectId&&scope.audience.length===1&&scope.audience[0]===scope.recipientId&&
    sources.current()&&sources.verifiedAuthor(Object.freeze({...input}))===scope.subjectId;
  const acknowledge=(turnId:number,answer:boolean)=>{
    if(proposed?.turnId!==turnId||!admission.current()||admission.signal.aborted)return;
    if(answer!==(proposed.kind==='topic'&&proposed.choice.by==='continuation'))return;
    upcoming={...proposed,until:Date.now()+clarificationTtlMs};
    proposed=undefined;
  };
  read.questionDelivered=turnId=>acknowledge(turnId,false);
  read.answerDelivered=turnId=>acknowledge(turnId,true);
  read.clearClarification=()=>{proposed=upcoming=undefined;};
  return read;
}

export function factInstruction(facts:TurnFacts){
  return [
    facts.address==='formal'?'Обращайся к собеседнику на «вы».':facts.address==='familiar'?'Обращайся к собеседнику на «ты».':'',
    facts.length==='compact'?'Отвечай кратко.':facts.length==='detailed'?'Дай подробный ответ.':'',
    facts.recall==='current'?'Опирайся только на предыдущие реплики этого звонка. Если факта в них нет, уточни вопрос. Не придумывай воспоминаний.':'',
    facts.recall==='history'?'Отвечай по смыслу. Используй только подтверждённые слова собеседника и текущий разговор. Если нужного сведения нет, уточни одну деталь. Не утверждай, что собеседник никогда об этом не говорил.':'',
    facts.afterQuestion?'Если человек просто ответил на твой вопрос, откликнись одной короткой фразой и дай ему продолжить. Обойдись без встречного вопроса и просьб рассказать подробнее. Тему уже назвали. Одно «да» на вопрос об известности результата не означает успеха. Впечатление и решение других людей могут различаться. Не додумывай исход. Если человек сам задал вопрос или сменил тему, ответь по существу.':'',
    facts.price?'Цена указана отдельно в данных тестового каталога в рублях.':'',
    facts.recalledTopic?'Тебе доступно конкретное воспоминание. Сразу назови его по смыслу. Обойдись без комментариев о работе памяти и предположений о том, что собеседник рассказывал. Не обещай сохранение сведений.':
      'Не обещай запомнить, напомнить или спросить позже. Если тебя об этом просят, просто откликнись на саму тему.',
  ].filter(Boolean).join('\n');
}
