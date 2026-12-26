// Explicit offline browser fixture. No service, credentials or audio device.
import assert from 'node:assert/strict'
import { chromium } from 'playwright'
import { runSteps } from './at03-browser-logic.ts'

const browser=await chromium.launch({channel:process.env.CHROME_CHANNEL})
try {
  const page=await browser.newPage()
  await page.route('**/*',route=>route.abort())
  await page.setContent(`<main>
    <select aria-label="Преподаватель"><option>tutor</option><option>mentor</option></select>
    <textarea aria-label="Ваш ответ"></textarea><button>Отправить</button><output></output>
    </main><script>
    document.querySelector('button').onclick=()=>{
      const value=document.querySelector('textarea').value;
      document.querySelector('output').textContent+=value+' ';
    }
    </script>`)
  const seen:string[]=[], checkpoints:string[]=[]
  const result=await runSteps(async step=>{
    if(step.id==='addition_guitar')throw Error('Injected failure')
    if(step.id==='mentor_hotel')await page.getByRole('combobox').selectOption('mentor')
    await page.getByLabel('Ваш ответ').fill(step.id)
    await page.getByRole('button',{name:'Отправить'}).click()
    seen.push(step.id)
    return step.id==='correction_viola'?'unproven':'confirmed'
  },(step,status)=>{checkpoints.push(step.id+':'+status)})
  assert.equal(result.status,'unproven')
  assert.deepEqual(seen,['promise_cafe','scene_cafe','grade_cafe','weather_first','weather_repeat',
    'weather_other','advance_hotel','scene_hotel','mentor_hotel','resume_cafe','personal_check',
    'fact_violin','correction_viola'])
  assert.equal(await page.locator('output').textContent(),seen.join(' ')+' ')
  assert.equal(checkpoints.at(-1),'addition_guitar:failed')
  console.log('AT03 isolated browser fixture: 1 passed')
} finally {await browser.close()}
