import {useEffect,useState} from 'react'
import {learning,type LearningDTO as D} from '@persea/courses-contracts'
const levels:Record<string,string>={complete:'Выполнено',incorrect:'Ошибка',partial:'Частично',unobserved:'Нет наблюдения',revoked:'Отозвано',disputed:'На пересмотре'}
type Props={csrf:string,run:(fn:()=>Promise<void>)=>void}
function ClarificationFields() {
 const [text,setText]=useState(''),[confirmed,confirm]=useState(false)
 return <fieldset><legend>Уточнение ответа · необязательно</legend>
 <label>Моё уточнение <textarea name="clarification" value={text} maxLength={2000}
   onChange={e=>{setText(e.target.value);confirm(false)}}/></label>
 {text.trim()&&<label><input type="checkbox" name="clarificationConfirmed" checked={confirmed}
   required onChange={e=>confirm(e.target.checked)}/> Подтверждаю, что это моё уточнение для пересмотра</label>}
 <small>Исходная работа сохранится. Уточнение не означает автоматического зачёта.</small>
 </fieldset>
}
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
 {item.nativeVerdict !== undefined && <p>Общий вердикт преподавателя · {
   item.nativeVerdict === 'correct' ? 'верно' : item.nativeVerdict === 'incorrect' ? 'неверно'
     : item.nativeVerdict === 'partial' ? 'частично' : 'не подтверждён'
 }. Ниже приведены решения по отдельным критериям.</p>}
 {!all.reviewer&&<details><summary>Сданная версия и авторство частей</summary>
 {(item.parts||[]).map(p=><div key={p.id}><small>{p.label} · {p.author==='teacher'?'Принятая правка преподавателя':'Текст ученика'}</small><p>{p.text}</p></div>)}
 {item.attachments.map((a,i)=><details key={i}><summary>{a.name}</summary>{a.text}</details>)}
 </details>}
 {item.decisions.map(d=>{
 const base={submissionId,criterionId:d.criterionId,decisionRevision:d.revision}
 return <div key={d.criterionId+d.revision} className="lc-feedback">
 <small>{d.criterionId} · решение {d.revision}</small>
 <blockquote>{d.text}</blockquote>
 <p>{d.collaborative?'С правкой преподавателя':item.input==='text'?'Текст ученика':'Диктовка ученика'}{d.assisted.length>0?' · была помощь':''}</p>
 <b>{levels[d.status]||levels[d.level]}</b> · Основание по критерию — {d.reason}
 {Boolean(d.history?.length)&&<details><summary>История решения</summary><ol>{d.history?.map(h=><li key={h.revision}>
 Версия {h.revision} · {levels[h.status]||levels[h.level]||h.status} · {h.reason} · {new Date(h.created).toLocaleDateString('ru-RU')}
 </li>)}</ol></details>}
 {d.request&&<p>Причина обращения — {d.request}</p>}
 {d.clarification&&<div><small>Подтверждённое уточнение ученика</small><p>{d.clarification}</p></div>}
 {d.recommendation?<><p>Предложение проверяющего — {d.resolution==='revoke'?'отозвать':d.levelProposed?levels[d.levelProposed]:'оставить в силе'}. {d.recommendation}</p>
 {!all.reviewer&&<button className="primary" onClick={()=>run(async()=>{await learning('confirmReview',{id},base,options());await fresh()})}>Подтвердить пересмотр</button>}</>
 : (d.status==='current'||all.reviewer)&&<details><summary>{all.reviewer?'Предложить решение':'Оспорить вывод'}</summary>
 <form onSubmit={e=>{e.preventDefault();const form=new FormData(e.currentTarget);const reason=String(form.get('reason')).trim()
 run(async()=>{
 if(all.reviewer){
 const value=String(form.get('decision')) as 'uphold'|'revoke'|'complete'|'partial'|'incorrect'|'unobserved'
 const resolution=value==='uphold'||value==='revoke'?value:'reassess'
 await learning('review',{id},{...base,reason,resolution,correctedLevel:value==='uphold'||value==='revoke'?null:value},options())
 }else {
 const clarification=String(form.get('clarification')||'').trim()
 if(clarification&&form.get('clarificationConfirmed')!=='on')return
 await learning('appeal',{id},{...base,reason,clarification:clarification
   ? {text:clarification,confirmed:true as const} : null},options())
 }
 await fresh()})}}>
 {all.reviewer&&<select name="decision" aria-label="Предложение"><option value="uphold">Подтвердить исходное</option><option value="revoke">Отозвать</option>
 {['complete','partial','incorrect','unobserved'].map(k=><option key={k} value={k}>{levels[k]}</option>)}</select>}
 <textarea name="reason" placeholder="Основание" required/>
 {!all.reviewer&&d.canClarify&&<ClarificationFields/>}
 <button className="primary">Отправить</button></form></details>}
 </div>})}
 </article>})}</>
}
