import {socialTurnWithoutFacts} from './talker-reply.ts';
import type { CallMemory,FinalInput } from './call-memory.ts';
import { addressPreference,formalAddressRequest } from './memory-client.ts';
import { readUserProfile,type ProfileEndpoint,type UserProfileScope } from './profile-client.ts';
import type { ProductAdmission,ProductScope } from './product-access.ts';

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
}>;
export type SourcePolicy=(scope:ProductScope,characterId:string,callId:string)=>ProductSources|null;
export type TurnFacts=Readonly<{
  address?:Address;
  length?:Length;
  price?:Readonly<{code:string;rub:number}>;
  answer?:string;
  degraded?:boolean;
  simple?:boolean;
  recall?:'current'|'quote';
}>;
type Snapshot={current:()=>boolean;dispose?:()=>void;address?:Address;length?:Length;price?:TurnFacts['price']};
export type ReadTurn=((input:FinalInput,text:string,signal:AbortSignal)=>Promise<TurnFacts>)&{
  verified?:(input:FinalInput)=>boolean;
};

const unavailable='Сейчас не могу проверить эти сведения. Уточните, пожалуйста.';
const greeting=/^(?:привет|здравствуй(?:те)?|добрый (?:день|вечер)|hi|hello|hey)[.! ]*$/iu;
const recallQuestion=/(?:(?<!\p{L})(?:помнишь|помните|напомни(?:те)?)(?!\p{L})|что (?:мы|я) (?:(?:тебе|вам) )?(?:обсуждали|говорил|рассказывал|сказал)|как (?:мы договорились|ты ко мне обращаешься)|\b(?:remember|remind me|what did (?:i|we) (?:say|discuss|talk|tell)))/iu;
const priorCall=/(?:в прошл(?:ый раз|ом (?:разговоре|звонке|чате))|в предыдущем (?:звонке|разговоре)|из (?:прошлого|предыдущего) (?:разговора|звонка)|вчера|на прошлой неделе|\b(?:last (?:time|call|week)|previous (?:call|conversation)|yesterday)\b)/iu;
const addressQuestion=/(?:ко мне обраща|обраща\p{L}* ко мне|как мы договорились обращаться(?! с )|на [«"]?(?:вы|ты)(?!\p{L})|how (?:you |to )?address me)/iu;
function pastTopic(question:string){
  const words=question.replace(priorCall,' ').replace(/[?.!,…]+$/u,'').replace(/\s+/gu,' ').trim();
  if(/(?:о ч[её]м|about what)(?!\p{L})/iu.test(words))return;
  return words.match(/(?:^|\s)(?:про|об?|about)\s+(\p{L}[\p{L}\p{N} ]{2,79})$/iu)?.[1];
}
const catalogue=/^(?:сколько стоит|цена|price(?: of)?)\s+([a-z0-9-]{1,32})[.?! ]*$/iu;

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
  const read:ReadTurn=async(input,text,signal)=>{
    const question=text.trim();
    const code=question.match(catalogue)?.[1]?.toUpperCase();
    const recall=recallQuestion.test(question);
    const addressRecall=recall&&addressQuestion.test(question);
    const past=addressRecall||recall&&priorCall.test(question);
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
    if(past&&!addressRecall){
      if(!verified||!memory?.recall||sources&&!allowed())return {degraded:true,answer:unavailable};
      const topic=pastTopic(question);
      if(!topic)return {answer:'Уточните, о какой теме из прошлого разговора вы спрашиваете?'};
      const limit=AbortSignal.any([signal,admission.signal,AbortSignal.timeout(timeout)]);
      try{
        const result=await deadline(memory.recall(input,topic,limit),limit);
        try{
          if(!limit.aborted&&admission.current()&&scope.expiresAt>Date.now()&&result.current()&&(!sources||allowed())){
            return result.text?{answer:'В прошлом разговоре прозвучало «'+result.text+'»',recall:'quote'}:
              {answer:'Не нашла подтверждённой реплики по этой теме. Напомните подробности?'};
          }
        }finally{result.dispose();}
      }catch{/* Never fall through to a model for unavailable past conversations. */}
      return {degraded:true,answer:unavailable};
    }
    if(!code&&!recall&&socialTurnWithoutFacts(question))return {simple:true};
    const explicit=formalAddressRequest(text)?'formal':
      /^обращай(?:ся|тесь) ко мне на [«"]?ты[»"]?[.!]?$/iu.test(question)?'familiar':undefined;
    if(!memory?.preferences&&!profile&&!code&&!recall&&!explicit)return {simple:true};
    const stopped=AbortSignal.any([signal,admission.signal,AbortSignal.timeout(timeout)]);
    let degraded=false;
    const fetchOne=async(task:()=>Promise<Snapshot>)=>{
      try{
        stopped.throwIfAborted();
        const snapshot=await deadline(task(),stopped);
        return snapshot;
      }catch{degraded=true;return undefined;}
    };
    const [pair,shared,product]=await Promise.all([
      verified&&!explicit&&memory?.preferences?fetchOne(()=>memory.preferences!(input,stopped)):undefined,
      verified&&!explicit&&profile?fetchOne(async()=>{
        if(!allowed())throw new Error();
        const data=await readUserProfile(profile.endpoint,admission,profile.scope,undefined,stopped);
        if(data.dictionaryRevision!==profile.dictionaryRevision||data.hasMore)throw new Error();
        const sizes=new Set(data.features.filter(f=>f.field==='human.length'&&f.use==='apply_silently').map(f=>f.value));
        const [size]=sizes;
        const length:Length|undefined=sizes.size===1&&(size==='compact'||size==='balanced'||size==='detailed')?size:undefined;
        return {address:addressPreference(data.features.map(f=>({...f,field:f.field==='human.address'?'address':f.field}))),length,current:()=>!!sources?.current()&&Date.parse(data.expiresAt)>Date.now()};
      }):undefined,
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
    try{
      if(stopped.aborted||!admission.current()||scope.expiresAt<=Date.now())
        return {degraded:true,...(code||past?{answer:unavailable}:{})};
      const pairValid=pair?.current();
      if(pair&&!pairValid)degraded=true;
      // An unavailable or forbidden pair is not permission to replace it with a general profile.
      const share=(!memory?.preferences||pairValid)&&shared?.current()?shared:undefined;
      const address=explicit??(pairValid?pair?.address:undefined)??share?.address;
      if(address==='conflict')return {answer:'Как лучше к вам обращаться?'};
      const price=product?.current()?product.price:undefined;
      if(code&&!price)return {address,degraded:true,answer:unavailable};
      if(past){
        const known=pairValid&&pair?.address;
        return {address,degraded,answer:known?(pair?.address==='formal'?'Мы договорились обращаться на «вы».':
          'Мы договорились обращаться на «ты».'):unavailable};
      }
      return {address,price,length:share?.length,degraded,...(recall&&{recall:'current' as const})};
    }finally{pair?.dispose?.();}
  };
  if(sources)read.verified=input=>!!scope.subjectId&&scope.audience.length===1&&scope.audience[0]===scope.recipientId&&
    sources.current()&&sources.verifiedAuthor(Object.freeze({...input}))===scope.subjectId;
  return read;
}

export function factInstruction(facts:TurnFacts){
  return [
    facts.address==='formal'?'Обращайся к собеседнику на «вы».':facts.address==='familiar'?'Обращайся к собеседнику на «ты».':'',
    facts.length==='compact'?'Отвечай кратко.':facts.length==='detailed'?'Дай подробный ответ.':'',
    facts.recall==='current'?'Опирайся только на предыдущие реплики этого звонка. Если факта в них нет, уточни вопрос. Не придумывай воспоминаний.':'',
    facts.price?'Цена указана отдельно в данных тестового каталога в рублях.':'',
    'Не утверждай, что что-либо записано или сохранено между звонками.',
  ].filter(Boolean).join('\n');
}
