import LearningRecords from './LearningRecords'
import LearningPlan from './LearningPlan'
import LearningPreview from "./LearningPreview"
import {useEffect,useRef,useState} from 'react'
import {ArrowRight,BookOpen,ChartNoAxesCombined,ChevronLeft,GraduationCap,Orbit,ShieldCheck,Timer,NotebookPen} from 'lucide-react'
import {learning,LearningFailure,type LearningDTO as D} from '@persea/courses-contracts'
import LearningProgress from './LearningProgress'
import LearningVoice from './LearningVoice'
import MasterySession from './MasterySession'
import IntentWorkspace from './IntentWorkspace'
import { ExplanationQueue } from './ExplanationFeedback'
import './learning.css'

type Lesson=D['Lesson']
type Run=(fn:()=>Promise<void>)=>void
const phases:Record<string,string>={paused:'На паузе',complete:'Маршрут завершён',answer:'В работе',checking:'Проверяется',review:'Уточнение',observe:'Наблюдение',feedback:'Разбор',consent:'Выбор режима'}
const modes={training:'Практика',diagnostic:'Входная проба',assessment:'Самостоятельная работа',transfer:'Перенос навыка',review:'Повторение'}
const pilotNames:Record<string,string>={'pilot-f6':'Алина','pilot-f6-recheck':'Даниил','pilot-f9':'Никита','pilot-appsec':'Ева'}
const intentNames:Record<string,string>={'pilot-intent-request':'Проверка цели','pilot-intent-template':'Проверка программы',
 'pilot-intent-import':'Проверка источника','pilot-intent-change':'Проверка школьной программы',
 'pilot-intent-flex-request':'Проверка гибкой физики','pilot-intent-flex-template':'Проверка гибкого AppSec',
 'pilot-intent-f6-manual':'Проверка Ф6 вручную',
 'pilot-intent-voice':'Проверка голосового замысла','pilot-channel':'Проверка смены канала',
 'pilot-intent-voice-t022':'Проверка голосового маршрута А-17',
 'pilot-tools-f6':'Проверка инструментов Ф6','pilot-tools-f9':'Проверка инструментов Ф9',
 'pilot-tools-f6-web':'Проверка показа Ф6','pilot-tools-f6-assess':'Проверка самостоятельной Ф6',
 'pilot-f9-import-check':'Проверка импорта Ф9',
 'pilot-tools-f6-compose':'Проверка композиции Ф6',
 'pilot-dt5-f6':'Проверка разбора Ф6',
 'pilot-dt5-f6-next':'Повторная проверка разбора Ф6',
 'pilot-dt5-f6-assessment':'Самостоятельная проверка разбора Ф6',
 'pilot-dt5-f6-diagnostic':'Проверка диагностики Ф6',
 'pilot-dt5-f6-diagnostic-next':'Повторная диагностика Ф6',
 'pilot-dt5-f6-card':'Проверка карточки Ф6',
 'pilot-transfer-f6':'Проверка переноса Ф6',
 'pilot-f6-f1':'Проверка самостоятельной F1',
 'pilot-f6-f1-recheck':'Повторная проверка самостоятельной F1',
 'pilot-f6-f1-ac02':'Проверка ответа и диктовки F1',
 'pilot-f9-ac03':'Проверка самостоятельной работы Ф9',
 'pilot-manual-f6':'Ручной урок Ф6', 'pilot-manual-f9':'Ручной урок Ф9',
 'pilot-manual-f6-transfer':'Ручной перенос Ф6',
 'pilot-a17-privacy-check':'Проверка защиты превью А-17',
 'pilot-manual-appsec':'Ручной урок А-17',
 'pilot-tools-appsec':'Проверка инструментов AppSec'}
const levels:Record<string,string>={complete:'Выполнено',incorrect:'Есть ошибка',partial:'Частично',unobserved:'Нет данных',disputed:'Оспорено',revoked:'Отозвано',pending:'На проверке'}
const pilotSubject=(key:string)=>key.includes('f6')?'Ф6':key.includes('f9')?'Ф9':'AppSec'
const write=(csrf:string,version:number)=>({csrf,version,key:crypto.randomUUID()})
const wait=(ms:number)=>new Promise(resolve=>setTimeout(resolve,ms))
export default function Learning(){
 const [ready,setReady]=useState<boolean>()
 useEffect(()=>{
  // Anonymous GET distinguishes a mounted, session-protected API from old Web static files.
  fetch('/v2/courses/capabilities',{credentials:'omit',cache:'no-store',redirect:'error',signal:AbortSignal.timeout(30000)})
    .then(r=>setReady(r.status===401)).catch(()=>setReady(false))
 },[])
 if(ready)return <LearningSession/>
 return <div className="lc"><main><h1>Учебная мастерская</h1>{ready===false
   ? <><p>Сервер пока не поддерживает этот режим или временно недоступен. Работа не отправлялась.</p><a href="/">Английский A1</a></>
   : <p role="status">Проверяем доступные курсы…</p>}</main></div>
}

function LearningSession(){
 const incoming=useRef((()=>{
  const url=new URL(location.href), q=url.searchParams
  return q.get('course') && q.get('intent') ? {course:q.get('course')!,intent:q.get('intent')!,preview:q.get('intentPreview')} : null
 })())
 const [readOnly,freeze]=useState(false)
 const [preview,prepare]=useState(()=>new URLSearchParams(location.search).get('course')||"")
 const [catalog,setCatalog]=useState<D['Catalog']>(),[lesson,setLesson]=useState<Lesson>(),[csrf,auth]=useState(''),[teacher,select]=useState(''),[page,go]=useState('home'),[busy,block]=useState(false),[error,warn]=useState(''),[who,user]=useState(sessionStorage.labWho||'')
 const [masteryId,setMasteryId]=useState('')
 const [masteryTitle,setMasteryTitle]=useState('')
 const [masterySupported,setMasterySupported]=useState(false)
 const [intentSupported,setIntentSupported]=useState(false)
 const run:Run=async fn=>{
  if(busy)return
  block(true);warn('')
  try{await fn()}catch(e){
   let message='Сервис временно недоступен. Обновите данные.'
   if(e instanceof LearningFailure){
    if(e.status===401){auth('');setLesson(undefined);setCatalog(undefined);message='Войдите заново, чтобы продолжить.'}
    else if(e.code==='unknown'&&e.key){
     try{const r=await learning('operation',{key:e.key});message='Запрос найден. '+(r.state==='confirmed'?'Действие сохранено.':'Идёт обработка.')+' Обновите данные.'}catch{message='Ответ не получен. Проверьте состояние перед повтором.'}
    }else if(e.code==='incomplete_mapping')message='Это задание уже знакомо. Продолжите текущий курс или выберите новую программу.'
    else if(e.code==='paused')message='Показ приостановлен. Проверьте доступность материалов.'
    else if(e.status===409)message='Состояние изменилось. Обновите данные перед продолжением.'
    else if(e.status===422)message='Проверьте заполнение полей.'
   }
   warn(message)
  }finally{block(false)}
 }
 const refresh=async()=>{
  const caps=await learning('capabilities',{})
  if(caps.schemaVersion!=='2')throw new LearningFailure('capability_missing',409)
  freeze(!caps.writable)
  setMasterySupported(caps.features.includes('mastery.v1'))
  setIntentSupported(caps.features.includes('intent.v1'))
  const c=await learning('catalog',{})
  const supported=new Set<string>([...caps.features,...caps.subjects])
  setCatalog({...c,courses:c.courses.filter(course=>course.requiredCapabilities.every(k=>supported.has(k)))});select(t=>t||c.teachers.at(-1)?.id||'')}
 async function login(actor?:string){
  const r=await fetch(actor?'/lab/login/'+actor:'/v1/courses/session',{method:actor?'POST':'GET'})
  if(!r.ok){auth('');return}
  if(actor){sessionStorage.labWho=actor;user(actor)}
  auth((await r.json()).csrf)
  const link=incoming.current
  incoming.current=null
  if(link){
   try{
    const intent=await learning('intentView',{id:link.intent})
    if(intent.request.course!==link.course)throw new Error('course')
    if(link.preview)await learning('intentPreviewView',{id:link.intent,previewId:link.preview})
    const url=new URL(location.href)
    url.searchParams.set('course',link.course);url.searchParams.set('intent',link.intent)
    if(link.preview)url.searchParams.set('intentPreview',link.preview)
    history.replaceState(null,'',url);prepare(link.course)
   }catch{
    const url=new URL(location.href)
    for(const k of ['course','intent','intentPreview'])url.searchParams.delete(k)
    history.replaceState(null,'',url);prepare('');warn('Ссылка недоступна для выбранного профиля.')
   }
  }else if(actor){
   const url=new URL(location.href)
   for(const k of ['enrollment','preview','course','intent','intentPreview'])url.searchParams.delete(k)
   history.replaceState(null,'',url);prepare('')
  }
  if(['teacher','alternate'].includes(actor||who)){go('records');return}
  await refresh()
  const requested=new URLSearchParams(location.search).get('enrollment')
  if(requested)await open(requested)
 }
 useEffect(()=>{if(who)run(()=>login())},[])
 async function open(id:string){
 {
  const fresh=await learning('catalog',{})
  const enrollment=fresh.enrollments.find(e=>e.id===id)
  if(!enrollment)throw new LearningFailure('unavailable',404)
  if(enrollment.requiredCapabilities.includes('mastery.v1') || new URLSearchParams(location.search).get('enrollment')===id){
   const url=new URL(location.href);url.searchParams.delete('preview');url.searchParams.delete('course');url.searchParams.delete('intent');url.searchParams.delete('intentPreview');url.searchParams.set('enrollment',id);history.replaceState(null,'',url)
   setMasteryId(id);setMasteryTitle(enrollment.title);setLesson(undefined);go('mastery');return
  }
 }
 const l=await learning('lesson',{id}).catch(e=>{
 if(e instanceof LearningFailure&&e.code==='version_conflict')return learning('lesson',{id})
 throw e
 });setLesson(l);go('lesson')}
 const reviewer=who==='teacher'||who==='alternate'
 const home=()=>reviewer?go('records'):run(async()=>{prepare("");go('home');setLesson(undefined);setMasteryId('');const url=new URL(location.href);url.searchParams.delete('enrollment');history.replaceState(null,'',url);await refresh()})
 const onOpen=(id:string)=>run(()=>open(id))
 const teachers=catalog?.teachers||[]
 return <div className="lc">
 <header><button className="lc-brand" onClick={home}><GraduationCap/>Persea</button>
 {csrf&&<div className="lc-row">{!reviewer&&<button onClick={home}><BookOpen/>Курсы</button>}{who!=='author'&&!reviewer&&<><button onClick={()=>go("records")}>Работы</button><button onClick={()=>go('shelf')}>Материалы</button><button onClick={()=>go('plan')}>План</button><button onClick={()=>go('settings')}>Настройки</button><button onClick={()=>go('progress')}><ChartNoAxesCombined/>Прогресс</button></>}
 <button onClick={()=>run(async()=>{
  await fetch('/v1/courses/session',{method:'DELETE',headers:{'X-CSRF-Token':csrf,'Idempotency-Key':crypto.randomUUID()}})
  const url=new URL(location.href);url.searchParams.delete('enrollment');url.searchParams.delete('preview');url.searchParams.delete('course');url.searchParams.delete('intent');url.searchParams.delete('intentPreview');history.replaceState(null,'',url)
  incoming.current=null
  prepare('');sessionStorage.removeItem('labWho');user('');auth('');setCatalog(undefined);setLesson(undefined)
  setMasteryId('');setMasteryTitle('');setMasterySupported(false);setIntentSupported(false);select('');freeze(false);go('home')
 })}>{reviewer?'Проверяющий':who==='author'?'Автор':who==='peer'?'Саша':pilotNames[who]||intentNames[who]||'Мира'} · сменить</button></div>}</header>
 <main aria-busy={busy}>
 {busy&&<div role="status" className="lc-busy">Синхронизация…</div>}
 {error&&<div role="alert" className="lc-alert">{error}<button onClick={()=>lesson?onOpen(lesson.enrollmentId):home()}>Обновить</button></div>}
 {readOnly&&csrf&&<p role="status">Работы сохранены. Можно читать начатые занятия. Отправка временно приостановлена.</p>}
 <fieldset disabled={busy || Boolean(csrf&&readOnly&&page!=='home'&&page!=='shelf')}>
 {!csrf?<div className="lc-welcome"><small>Локальный стенд</small><h1>Учебная мастерская</h1><p>Выберите учебный профиль. У каждого свой прогресс, черновики и материалы.</p>
 <div className="lc-row"><button className="primary" onClick={()=>run(()=>login('learner'))}>Войти как Мира <ArrowRight/></button><button onClick={()=>run(()=>login('peer'))}>Войти как Саша</button><button onClick={()=>run(()=>login("author"))}>Автор программы</button><details><summary>Профили пилота</summary>{Object.entries(pilotNames).map(([key,name])=><button key={key} onClick={()=>run(()=>login(key))}>{name} · {pilotSubject(key)}</button>)}</details><details><summary>Проверка замысла</summary>{Object.entries(intentNames).map(([key,name])=><button key={key} onClick={()=>run(()=>login(key))}>{name}</button>)}</details><details><summary>Проверяющий</summary><button onClick={()=>run(()=>login("teacher"))}>Вера</button><button onClick={()=>run(()=>login("alternate"))}>Илья</button></details></div></div>
 :page==='records'?<><LearningRecords {...{csrf,run}}/>{reviewer&&<ExplanationQueue key={who} account={who} csrf={csrf}/>}</>
 :page==='shelf'||page==='settings'?<Personal key={page} {...{run,csrf,page}}/>
 :page==='plan'?<LearningPlan csrf={csrf} onRefresh={home} onOpen={onOpen}/>
 :page==='progress'?<LearningProgress csrf={csrf} masterySupported={masterySupported} onRefresh={home} onOpen={onOpen}/>
 :page==='mastery'&&masteryId?<MasterySession key={who+':'+masteryId} id={masteryId} title={masteryTitle} csrf={csrf}
    account={who} teachers={teachers} changesSupported={intentSupported} home={home} openRecords={() => go('records')}/>
 :page==='lesson'&&lesson?<Workspace key={lesson.attemptId} {...{csrf,lesson,teachers,run,home}} refresh={()=>open(lesson.enrollmentId)}/>
 :preview && intentSupported && who!=='author' && !new URLSearchParams(location.search).has('preview')
 ? <IntentWorkspace key={preview} course={preview} edition={catalog?.courses.find(c=>c.description===preview)?.id||''} teacher={teacher} csrf={csrf} account={who}
    onGeneral={()=>{const url=new URL(location.href);url.searchParams.delete('intent');url.searchParams.delete('intentPreview');url.searchParams.set('course','physics-intro');history.replaceState(null,'',url);prepare('physics-intro')}}
    onOpen={id=>{prepare('');onOpen(id)}} onClose={()=>{prepare('');const url=new URL(location.href);for(const k of ['course','intent','intentPreview'])url.searchParams.delete(k);history.replaceState(null,'',url)}}/>
 :preview?<LearningPreview author={who==="author"} course={preview} teacher={teacher} csrf={csrf} masterySupported={masterySupported} onOpen={id=>{prepare("");onOpen(id)}} onClose={()=>{prepare("");const url=new URL(location.href);url.searchParams.delete('preview');url.searchParams.delete('course');history.replaceState(null,'',url)}}/>:catalog&&<>
 <small>Персональная библиотека</small><div className="lc-row"><h1>Мои курсы</h1><label>Преподаватель <select value={teacher} onChange={e=>select(e.target.value)}>{teachers.map(t=><option key={t.id} value={t.id}>{t.name}</option>)}</select></label></div>
 {catalog.enrollments.map(c=><button className="lc-enroll" key={c.id} onClick={()=>onOpen(c.id)}><span>{c.title}</span>{phases[c.description]} <ArrowRight/></button>)}
 <h2>Доступные программы</h2>
 <div className="lc-grid">{catalog.courses.map(c=>{
 const physics=c.requiredCapabilities.includes('motion.v1')
 return <article key={c.id}><div className={'lc-art '+(physics?'sci':'')}>{physics?<Orbit/>:<ShieldCheck/>}<small>{physics?'Физика':'Профессиональная практика'}</small></div>
 <h3>{c.title}</h3><p className="lc-row"><Timer/>{c.minutes} мин · с перерывами</p>
 {who!=="author"&&<button className="primary" onClick={()=>run(async()=>{
 const receipt=await learning('enroll',{}, {previousEnrollmentId:null,editionId:c.id,teacherId:teacher,capabilities:[...c.requiredCapabilities,...(masterySupported?['mastery.v1']:[])]},write(csrf,0))
 await open(receipt.resourceId!)
 })}>Начать курс <ArrowRight/></button>}{c.canPrepare!==false&&<button onClick={()=>prepare(c.description)}>{who==='author'?'Редактировать программу':'Подобрать программу'}</button>}</article>
 })}</div><p><a href="/">Английский A1</a></p>
 </>}
 </fieldset></main></div>
}

function Motion({lesson:l}:{lesson:Pick<Lesson,"coordinates"|"view">}){
 const points=l.coordinates||[],[frame,seek]=useState(0)
 if(!points.length)return null
 const ruler=l.view==='ruler',xs=points.map(p=>p[1]),min=Math.min(0,...xs),max=Math.max(1,...xs)
 const x=(n:number)=>50+(ruler?(n-min)/(max-min):n/points.at(-1)![0])*400
 const y=(n:number)=>ruler?67:180-155*(n-min)/(max-min)
 return <figure className="lc-motion">
 <svg viewBox={ruler?'0 0 500 130':'0 0 500 225'} role="img" aria-label={ruler?'Линейка в метрах':'Координата в метрах по времени в секундах'}>
 <path d={ruler?'M50 85H450':'M50 15V180H460'} stroke="currentColor" fill="none"/>
 {Array.from({length:max-min+1},(_,i)=>min+i).map(n=><g key={n}><text textAnchor="middle" x={ruler?x(n):28} y={ruler?110:y(n)+5}>{n}</text><path stroke="#a0b2c4" d={ruler?'M'+x(n)+' 77v14':'M50 '+y(n)+'h400'}/></g>)}
 {!ruler&&<><polyline stroke="#423ac7" strokeWidth="4" fill="none" points={points.map(([t,n])=>x(t)+','+y(n)).join(' ')}/>{points.map(([t,n])=><g key={t}><circle cx={x(t)} cy={y(n)} r={5} fill="#423ac7"/><text x={x(t)} y={203} textAnchor="middle">{t}</text></g>)}<text x="460" y="203">t, с</text><text x="10" y="14">x, м</text></>}
 {ruler&&<><circle cx={x(xs[frame])} cy="66" r="11" fill="#423ac7"/><text x="455" y="110">м</text></>}
 </svg>
 {ruler&&<label>Время {points[frame][0]} с · положение {xs[frame]} м<input type="range" min={0} max={points.length-1} value={frame} onChange={e=>seek(+e.target.value)}/></label>}
 <figcaption>{points.map(([t,n])=>t+' с → '+n+' м').join('  ·  ')}</figcaption></figure>
}
function Workspace({csrf,lesson:l,teachers,run,refresh,home}:{csrf:string,lesson:Lesson,teachers:D['Teacher'][],run:Run,refresh:()=>Promise<void>,home:()=>void}){
 const id=l.enrollmentId,active={attemptId:l.attemptId,generation:l.generation},keys=Object.keys(l.criteria)
 const [parts,change]=useState<Record<string,string>>(l.work?.parts||{}),[focus,pick]=useState(keys[0]),[source,input]=useState<D['Draft']['input']>('text'),[ok,confirm]=useState(true)
 const [file,attach]=useState(l.work?.attachments?.[0]?.text||''),[edit,setEdit]=useState<D['Edit']>(),[accepted,accept]=useState<string[]>([]),[dirty,touch]=useState(false)
 const [material,show]=useState<{id:string,content:string,format:string}>(),[note,annotate]=useState('')
 const can=(a:Lesson['actions'][number])=>l.actions.includes(a)
 const options=()=>write(csrf,l.version)
 const act=(action:D['Intervention']['action'],selection?:string)=>run(async()=>{
 await learning('act',{id},{...active,action,selection:selection??null,message:null},options())
 show(undefined)
 await refresh()
 })
 const materialClick=(pid:string)=>run(async()=>{
 await learning('act',{id},{...active,action:'example',selection:pid,message:null},options())
 const result=await learning('material',{id,materialId:pid,offset:'0'})
 await refresh();show({id:pid,...result})
 })
 const save=()=>run(async()=>{
 await learning('save',{id},{...active,parts,confirmed:ok,input:source,attachments:file?[{name:'notes.txt',text:file}]:[],baseRevision:l.work?.revision||0,acceptedEditIds:accepted},options())
 accept([]);touch(false);setEdit(undefined);await refresh()
 })
 const submit=()=>run(async()=>{
 const r=await learning('submit',{id},{...active,workRevision:l.work!.revision,attachmentIds:l.work!.attachmentIds},options())
 for(let i=0;i<15;i++){
 await wait(850)
 const result=await learning('operation',{key:r.key})
 if(!['queued','waiting'].includes(result.state))break
 }
 await refresh()
 })
 const setPart=(key:string,text:string)=>{change({...parts,[key]:text});touch(true);accept([])}
 const editable=l.phase==='answer'
 return <>
 <div className="lc-row"><button onClick={home}><ChevronLeft/>К курсам</button><small>{modes[l.mode]} · {l.stepNumber} из {l.totalSteps}</small>
 {can('pause')&&<button onClick={()=>act('pause')}>Пауза</button>}</div>
 <h1>{l.title}</h1><progress max={l.totalSteps} value={l.stepNumber}/>
 <div className="lc-columns"><div>
 <article>
 <small>{phases[l.phase]} · {l.variant}</small>
 <h2>{l.method}</h2>
 {l.instructions.map((s,i)=><p key={i}>{s}</p>)}
 {l.prompt&&<div className="lc-prompt">{l.prompt}</div>}
 <Motion lesson={l}/>
 {can('start')&&<button className="primary" onClick={()=>act('start')}>Перейти к вопросу</button>}
 {can('resume')&&<button className="primary" onClick={()=>act('resume')}>Продолжить</button>}
 {can('training')&&<div className="lc-row"><button className="primary" onClick={()=>act('training')}>Перейти к тренировке</button><button onClick={()=>act('clarify')}>Остаться в проверке</button></div>}
 {can('repeat')&&<button onClick={()=>act('repeat')}>Уточнить ответ</button>}
 {l.phase==='checking'&&<button onClick={()=>run(refresh)}>Проверить готовность</button>}
 {editable&&<>
 {keys.map(key=><label className="lc-field" key={key}>{l.criteria[key]}
 <textarea data-part={key} value={parts[key]||''} rows={3} placeholder="Ваш ответ" onFocus={()=>pick(key)} onChange={e=>{setPart(key,e.target.value);if(source!=='text')input('edited_transcript')}}/>
 {l.assistance[key]?.length>0&&<small>Была помощь</small>}</label>)}
 <details><summary>Приложение к работе · текст</summary><textarea aria-label="Текст приложения" value={file} onChange={e=>{attach(e.target.value);touch(true)}}/></details>
 <LearningVoice lesson={l} csrf={csrf} onRefresh={()=>run(refresh)} onTranscript={(text,confirmed)=>{setPart(focus,text);input('dictation');confirm(confirmed)}}/>
 {source!=='text'&&<label><input type="checkbox" checked={ok} onChange={e=>{confirm(e.target.checked);touch(true)}}/> Текст проверен</label>}
 <div className="lc-row"><button className="lc-outline" disabled={!dirty||!ok} onClick={save}>Сохранить черновик</button>
 <button disabled={!can('submit')||dirty||!ok} className="primary" onClick={submit}>Сдать работу <ArrowRight/></button></div>
 {dirty?<p>Есть несохранённые изменения</p>:l.work&&<p>Сохранено · версия {l.work.revision} · приложений {l.work.attachmentIds.length}</p>}
 {l.mode==='training'&&l.work&&<details><summary>Обсудить часть черновика</summary>
 <select aria-label="Строка" value={focus} onChange={e=>pick(e.target.value)}>{keys.map(k=><option key={k} value={k}>{l.criteria[k]}</option>)}</select>
 <p>Учитель получит только сохранённую строку</p><blockquote>{l.work.parts[focus]}</blockquote>
 <button disabled={!l.work.parts[focus]||dirty} onClick={()=>run(async()=>{
 const r=await learning('share',{id},{...active,part:focus,attachments:[]},options())
 setEdit(await learning('edit',{id,editId:r.resourceId!}));await refresh()
 })}>Показать строку</button>
 {edit&&<><p>{edit.proposal}</p>
 {edit.conflict||dirty?<p>Строка изменилась. Предложение устарело.</p>:<button onClick={()=>{setPart(edit.part,edit.proposal);accept([edit.id]);setEdit(undefined)}}>Применить к черновику</button>}
 <button onClick={()=>run(async()=>{await learning('declineEdit',{id,editId:edit.id},active,options());setEdit(undefined);await refresh()})}>Отклонить</button></>}
 </details>}
 </>}
 {l.feedback.map(f=><div key={f.criterionId} className={'lc-feedback '+f.status}><b>{l.criteria[f.criterionId]}</b><p>{l.work?.parts[f.part]}</p><strong>{levels[f.status]}</strong> · {f.reason}{f.assistance.length>0&&<p>С помощью</p>}</div>)}
 {can('next')&&<button className="primary" onClick={()=>act('next')}>Дальше <ArrowRight/></button>}
 {l.phase==='complete'&&<button onClick={home}>Вернуться к курсам</button>}
 </article></div>
 <div><article><small>Преподаватель</small><h2>{teachers.find(t=>t.id===l.teacherId)?.name}</h2>
 {can('changeTeacher')&&teachers.filter(t=>t.id!==l.teacherId).map(t=><button key={t.id} onClick={()=>act('changeTeacher',t.id)}>Сменить · {t.name}</button>)}
 {editable&&<><button onClick={()=>act('clarify','compact')}>Объяснять короче</button><button onClick={()=>act('clarify','example')}>Начинать с примера</button>
 {l.mode!=='training'&&<button onClick={()=>act('hint')}>Нужна подсказка</button>}</>}
 </article>
 {l.materials.length>0&&<article><small>Материалы</small>{l.materials.map(m=><button key={m.id} disabled={!editable} onClick={()=>materialClick(m.id)}>{m.title} · {m.language.toUpperCase()} · {m.reason}</button>)}
 {material&&<><Resource {...material}/><textarea aria-label="Личная заметка" value={note} onChange={e=>annotate(e.target.value)}/>
 {(['note','bookmark','explanation'] as const).map((kind,i)=><button key={kind} onClick={()=>run(async()=>{
 await learning('note',{id},{placement:material.id,position:0,kind,text:note},options());annotate('');await refresh()
 })}><NotebookPen/>{['Заметка','Закладка','Моё объяснение'][i]}</button>)}</>}
 </article>}
 {l.notes.length>0&&<article><small>Мои записи</small>{l.notes.map((n,i)=><p key={i}>{n.placement} · {n.text}</p>)}</article>}</div>
 </div></>
}
function Resource({content,format}:Pick<D['Content'],'format'|'content'>){
 if(format==='animation'){
  try{
   const data=JSON.parse(content)
   if(Array.isArray(data.points))return <Motion lesson={{view:'ruler',coordinates:data.points.map((p:number[])=>p.slice(-2))}}/>
  }catch{return <p>Нет доступных кадров.</p>}
 }
 return <div className="lc-prompt">{format==='link'&&content.startsWith('https://')?<a href={content} rel="noreferrer" target="_blank">Открыть источник</a>:content}</div>
}
function Personal({run,csrf,page}:{run:Run,csrf:string,page:string}){
 const [prefs,set]=useState<D['Settings']>(),[shelf,load]=useState<D['Shelf']>(),[item,show]=useState<D['Content']>(),[saved,flag]=useState(false)
 useEffect(()=>{run(async()=>page==='settings'?set(await learning('preferences',{})):load(await learning('shelf',{})))},[])
 if(prefs)return <><h1>Как учиться</h1><article onChange={()=>flag(false)}>
 <label>Источники для персонализации <select value={prefs.mode} onChange={e=>set({...prefs,mode:e.target.value as D['Settings']['mode']})}>
 <option value="learning">Только обучение</option><option value="passive">Учитывать общение с агентами</option><option value="proactive">Разрешать инициативные предложения</option></select></label>
 <p><label><input type="checkbox" checked={prefs.personalization} onChange={e=>set({...prefs,personalization:e.target.checked})}/> Учитывать мои предпочтения и стиль преподавателя</label></p>
 <p>Изменение настроек не меняет оценки. Гипотезы из общения требуют отдельной проверки.</p>
 <button className="primary" onClick={()=>run(async()=>{await learning('configure',{},prefs,write(csrf,prefs.version));set(await learning('preferences',{}));flag(true)})}>Сохранить настройки</button>
 {saved&&<p>Настройки сохранены</p>}</article></>
 return <><h1>Мои материалы</h1><p>Материалы тренировки доступны после первого просмотра. Во время самостоятельной работы доступ к подсказкам ограничен.</p>
 {shelf?.items.map(r=><article key={r.id+r.placement}><button onClick={()=>run(async()=>{show(undefined);show(await learning('readAgain',{id:r.id,placement:r.placement,offset:'0'}))})}>{r.title} · версия {r.version}</button>
 {r.notes.map((n,i)=><p key={i}>{n.text||'Закладка'}</p>)}</article>)}
 {item&&<Resource {...item}/>}</>
}
