import assert from 'node:assert/strict'
import {chromium} from 'playwright'
const origin='http://127.0.0.1:19550'
const b=await chromium.launch({channel:'chrome'})
const p=await b.newPage()
p.setDefaultTimeout(100000)
const button=(name)=>p.getByRole('button',{name,exact:true})
const ready=async()=>{
 await p.locator('main>fieldset:not([disabled])').waitFor({state:'attached'})
 const err=p.locator('.lc-alert')
 if(await err.count())throw Error(await err.innerText())
}
const click=async (name)=>{await button(name).click();await ready();console.log(name)}
let lesson
const leaks=[]
p.on('response',async r=>{
 if(!r.url().includes('/v2/courses/'))return
 if(!r.ok())console.error(r.status(),r.url().split('/').at(-1))
 const data=await r.json().catch(()=>null)
 if(/"(evaluationRef|evaluation|rubric|providerToken|rubricKey|rawResponse|account_revision)":/.test(JSON.stringify(data)))leaks.push(r.url())
 if(r.url().endsWith('/lesson')&&r.ok())lesson=data
})
const answers={
 'start-tablet':{retention:'Ирина снова открывает сохранённый документ.'},
 'A-17':{retention:'Анна открывает свой сохранённый черновик после повторного входа.',visibility:'Борису недоступны содержимое, заголовок и превью даже без сети.',authorship:'Ждать возвращения Анны и подтверждения её прав, затем отправить от её имени.'},
 homework:{retention:'Нина снова открывает сохранённый документ.',visibility:'Олег не видит текст, заголовок и превью.',authorship:'После входа Нины проверить права и отправить от её имени.'},
 report:{retention:'Сохранить отчёт для Ольги, проверить доступ после её входа.',visibility:'Проверить от лица Максима отсутствие заголовка в списке, превью в уведомлениях и доступа к содержимому.',authorship:'Дождаться входа Ольги и проверить её полномочия. Отправить от её имени, сверить автора в журнале.'}
}
try{
 const login=await p.request.post(origin+'/lab/login/qa-mobile',{headers:{Origin:origin}})
 assert.ok(login.ok())
 await p.addInitScript(()=>sessionStorage.labWho='qa-mobile')
 await p.goto(origin+'/?learning=1')
 await p.locator('.lc-grid').waitFor()
 const resume=p.locator('.lc-enroll').filter({hasText:'Mobile AppSec'})
 if(await resume.count())await resume.first().click()
 else{
 await p.locator('.lc-grid article').filter({hasText:'Mobile AppSec'}).getByText('Подобрать программу').click()
 await p.locator('dialog select').first().selectOption('request')
 await button('Показать программу').click();console.log('preview')
 await button('Начать обучение').waitFor()
 assert.match(await p.locator('dialog').innerText(),/общего планшета/)
 await button('Начать обучение').click();console.log('enroll')
 }
 await p.locator('.lc-columns').waitFor()
 for(let i=0;i<26;i++){
 await ready()
 await p.waitForTimeout(120)
 const l=lesson
 console.log(l.stepId,l.phase,l.version,l.feedback.map(f=>f.status))
 if(l.phase==='complete')break
 if(l.phase==='checking'){await click('Проверить готовность');continue}
 if(l.phase==='feedback'){
 if(l.stepId==='proposal')assert.ok(l.feedback.some(f=>f.status==='incorrect'))
 else assert.ok(l.feedback.every(f=>f.status==='complete'))
 await click('Дальше');continue
 }
 assert.equal(l.phase,'answer')
 const fields=answers[l.variant]
 const part=k=>p.locator('[data-part="'+k+'"]')
 if(l.stepId==='example'){
 for(const lang of ['RU','EN']){
 const material=p.locator('.lc-columns article button').filter({hasText:'· '+lang+' ·'}).first()
 await material.click();await ready()
 await p.getByLabel('Личная заметка').fill('Проверить видимость при смене сотрудника · '+lang)
 await click('Заметка')
 }
 }
 for(const k of Object.keys(l.criteria))await part(k).fill(k==='visibility'&&l.stepId==='proposal'?'Борис видит заголовок, но не содержимое и не превью.':fields[k]||fields.authorship)
 if(['homework','practice'].includes(l.stepId)){
 await p.getByText('Приложение к работе · текст').click()
 await p.getByLabel('Текст приложения').fill('Проверить состояние после повторного входа. Сверить автора документа.')
 }
 await click('Сохранить черновик')
 if(l.stepId==='example'){
 await p.locator('summary').filter({hasText:'Обсудить часть'}).click()
 await click('Показать строку')
 await click('Отклонить')
 await click('Пауза')
 await click('Продолжить')
 assert.ok(lesson.assistance.visibility.length)
 }
 await click('Сдать работу')
 }
 assert.equal(lesson.phase,'complete')
 await click('Прогресс')
 await p.getByText('Mobile AppSec',{exact:false}).first().waitFor()
 assert.deepEqual(leaks,[])
 console.log('AppSec OK')
}catch(e){
 console.log((await p.locator('body').innerText()).slice(-850))
 throw e
}finally{await b.close()}
