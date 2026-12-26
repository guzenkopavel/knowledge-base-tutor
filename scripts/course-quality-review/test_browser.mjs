// Explicit local browser test. Synthetic tones only, system audio muted.
import test from 'node:test'
import assert from 'node:assert/strict'
import { chromium } from 'playwright'
import { mkdtempSync, realpathSync, chmodSync, rmSync, readFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, dirname } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { execFileSync } from 'node:child_process'

test('two isolated offline listening sessions export independently', async () => {
  const root = realpathSync(mkdtempSync(join(tmpdir(), 'quality-review-')))
  chmodSync(root, 0o700)
  const here = dirname(fileURLToPath(import.meta.url))
  const python = process.env.PYTHON || 'python3'
  const run = args => execFileSync(python, ['-B', ...args], {
    cwd: here, encoding:'utf8', env:{PATH:process.env.PATH, PYTHONDONTWRITEBYTECODE:'1'},
  })
  let browser
  try {
    run(['-c', 'from pathlib import Path; from test_review import fixture; import sys; fixture(Path(sys.argv[1]))', root])
    run(['review.py','prepare','--rows',join(root,'rows.json'),'--samples',join(root,'samples'),
      '--out',join(root,'sessions')])
    browser = await chromium.launch({channel:process.env.CHROME_CHANNEL,
      args:['--mute-audio','--disable-background-networking','--autoplay-policy=no-user-gesture-required']})
    for (const participant of [1,2]) {
      const context = await browser.newContext({serviceWorkers:'block'})
      await context.route(/^https?:/, route => route.abort())
      const page = await context.newPage()
      await page.goto(pathToFileURL(join(root,'sessions','review-'+participant+'.html')).href)
      assert.equal(await page.locator('#progress').textContent(),'0 / 4')
      assert.equal(await page.locator('audio').count(),1)
      // No implicit submission before independence and playback.
      page.once('dialog', dialog => dialog.accept())
      for (const id of ['meaning','intelligible','natural']) await page.locator('#'+id).selectOption('yes')
      await page.locator('#save').click()
      assert.equal(await page.locator('#progress').textContent(),'0 / 4')
      await page.locator('#independent').check()
      for (let i=0;i<4;i++) {
        await page.locator('#play').click()
        await page.waitForFunction(() => document.querySelector('audio').ended)
        await page.locator('#position').fill('10')
        for (const id of ['meaning','intelligible','natural']) await page.locator('#'+id).selectOption('yes')
        await page.locator('#save').click()
      }
      await page.locator('#export').click()
      const target = join(root,'review-'+participant+'.json')
      const payload = await page.locator('#export-data').inputValue()
      execFileSync(python, ['-B','review.py','save','--session-dir',join(root,'sessions'),'--out',target],
        {cwd:here,input:payload,env:{PATH:process.env.PATH,PYTHONDONTWRITEBYTECODE:'1'}})
      assert.equal(JSON.parse(readFileSync(target,'utf8')).records.length,4)
      await context.close()
    }
    const report = JSON.parse(run(['review.py','report','--rows',join(root,'rows.json'),
      '--samples',join(root,'samples'),'--session-dir',join(root,'sessions'),
      '--review',join(root,'review-1.json'),'--review',join(root,'review-2.json')]))
    assert.equal(report.matrix.find(c=>c.version==='A'&&c.engine==='reference'&&c.mode==='review'&&
      c.profile==='G'&&c.lesson==='cafe').voice['C7:A04_A11'],'pass')
  } finally {
    await browser?.close()
    rmSync(root,{recursive:true,force:true})
  }
})
