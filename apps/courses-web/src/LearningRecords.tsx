import {useEffect,useState} from 'react'
import {learning,type LearningDTO as D} from '@persea/courses-contracts'
const levels:Record<string,string>={complete:'Выполнено',incorrect:'Ошибка',partial:'Частично',unobserved:'Нет наблюдения',revoked:'Отозвано',disputed:'На пересмотре'}
type Props={csrf:string,run:(fn:()=>Promise<void>)=>void}
export default function LearningRecords({csrf,run}:Props){
 const [all,set]=useState<D['Records']>(),[included,filter]=useState(false)
 async function fresh(){set(await learning('records',{}))}
 useEffect(()=>{void fresh().catch(()=>set(undefined))},[])
 if(!all)return <button onClick={()=>run(fresh)}>Загрузить работы</button>
 return <><h1>{all.reviewer?'Оспоренные фрагменты':'Мои работы'}</h1>
 {!all.reviewer&&<label><input type="checkbox" checked={included} onChange={e=>filter(e.target.checked)}/> Только портфолио</label>}
 {all.items.length===0&&<p>Пока нет работ.</p>}
 {all.items.filter(item=>!included||item.included).map(item=>{
 const {enrollmentId:id,submissionId,version}=item
 const options=()=>({key:crypto.randomUUID(),csrf,version})
 return <article key={submissionId}>
 <div className="lc-row"><h2>{item.variant} · версия {item.workRevision}</h2>
 {!all.reviewer&&<button className="lc-outline" onClick={()=>run(async()=>{
 await learning('portfolio',{id},{submissionId,decisionRevision:Math.max(...item.decisions.map(d=>d.revision)),include:!item.included},options());await fresh()
 })}>{item.included?'Убрать из портфолио':'В портфолио'}</button>}</div>
 {item.decisions.map(d=>{
 const base={submissionId,criterionId:d.criterionId,decisionRevision:d.revision}
 return <div key={d.criterionId+d.revision} className="lc-feedback">
 <small>{d.criterionId} · решение {d.revision}</small>
 <blockquote>{d.text}</blockquote>
 <p>{d.collaborative?'С правкой преподавателя':item.input==='text'?'Текст ученика':'Диктовка ученика'}{d.assisted.length>0?' · была помощь':''}</p>
 <b>{levels[d.status]||levels[d.level]}</b> · {d.reason}
 {d.request&&<p>Причина обращения — {d.request}</p>}
 {d.recommendation?<><p>Предложение проверяющего — {d.resolution==='revoke'?'отозвать':d.levelProposed?levels[d.levelProposed]:'оставить в силе'}. {d.recommendation}</p>
 {!all.reviewer&&<button className="primary" onClick={()=>run(async()=>{await learning('confirmReview',{id},base,options());await fresh()})}>Подтвердить пересмотр</button>}</>
 : (d.status==='current'||all.reviewer)&&<details><summary>{all.reviewer?'Предложить решение':'Оспорить вывод'}</summary>
 <form onSubmit={e=>{e.preventDefault();const form=new FormData(e.currentTarget);const reason=String(form.get('reason')).trim()
 run(async()=>{
 if(all.reviewer){
 const value=String(form.get('decision')) as 'uphold'|'revoke'|'complete'|'partial'|'incorrect'|'unobserved'
 const resolution=value==='uphold'||value==='revoke'?value:'reassess'
 await learning('review',{id},{...base,reason,resolution,correctedLevel:value==='uphold'||value==='revoke'?null:value},options())
 }else await learning('appeal',{id},{...base,reason},options())
 await fresh()})}}>
 {all.reviewer&&<select name="decision" aria-label="Предложение"><option value="uphold">Подтвердить исходное</option><option value="revoke">Отозвать</option>
 {['complete','partial','incorrect','unobserved'].map(k=><option key={k} value={k}>{levels[k]}</option>)}</select>}
 <textarea name="reason" placeholder="Основание" required/><button className="primary">Отправить</button></form></details>}
 </div>})}
 {item.attachments.map((a,i)=><details key={i}><summary>{a.name}</summary>{a.text}</details>)}
 </article>})}</>
}
