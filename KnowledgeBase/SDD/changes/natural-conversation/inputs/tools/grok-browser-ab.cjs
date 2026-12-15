// Usage: node grok-browser-ab.cjs CORPUS_DIR ROWS.jsonl REPEAT CONCURRENCY [case-id ...]
// PLAYWRIGHT_MODULE can point to the Playwright package used by playwright-cli.
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright');

const hash = data => crypto.createHash('sha256').update(data).digest('hex');
const urls = { off: process.env.AB_OFF_URL || 'http://127.0.0.1:4392', llm: process.env.AB_LLM_URL || 'http://127.0.0.1:4393' };
const profile = {
  stt: 'grok-voice-transcribe-2.0', turnModel: 'smart-turn-v3.2-cpu', llm: 'dealignai/GLM-5.3-Flash-UNCENSORED-TEE',
  glmVoiceOutput: 'stream', tts: 'google/gemini-3.8-flash-lite-tts', voice: 'Sulafat', jev: 'typesafe/jev-1.14',
  jevMode: 'active', convfillMode: 'off', project: 'voice-demo', persona: 'companion',
};

function installCapture() {
  const q = window.study = { events: [], errors: [], transcripts: [] };
  const native = window.WebSocket;
  const add = (name, detail) => q.events.push({ name, at: performance.now(), ...detail });
  window.WebSocket = class extends native {
    constructor(...args) {
      super(...args);
      this.addEventListener('message', event => {
        if (typeof event.data !== 'string' || event.data.startsWith('{"type":"audio",')) return;
        const m = JSON.parse(event.data);
        if (m.type === 'call_info') q.callId = m.callId;
        if (m.type === 'state') q.state = m.state;
        if (m.type === 'error') q.errors.push(m.component || 'call');
        if (m.type === 'ended') q.ended = true;
        if (m.type === 'transcript' && m.role === 'user' && m.final)
          q.transcripts.push({ text: m.text, turnId: m.turnId, at: performance.now() });
        if (m.type === 'audio_end') add('audio_end', {turnId:m.turnId});
      });
    }
    send(value) {
      if (typeof value === 'string' && value.startsWith('{"type":"diagnostic"')) {
        const m = JSON.parse(value);
        if (['playback.started', 'playback.segment_played', 'playback.done', 'latency.first_content_audio'].includes(m.name))
          add(m.name, { turnId:m.detail.turnId, segmentId:m.detail.segmentId, value:m.detail.value, delay:m.detail.measurementDelayMs });
      }
      return super.send(value);
    }
  };
  navigator.mediaDevices.getUserMedia = async () => {
    const context = new AudioContext();
    const destination = context.createMediaStreamDestination();
    window.studyMic = { context, destination };
    return destination.stream;
  };
}

async function inject() {
  const { context, destination } = window.studyMic;
  const clip = await context.decodeAudioData(await (await fetch('/__study/input.wav')).arrayBuffer());
  await context.resume();
  const samples = clip.getChannelData(0), frame = Math.round(clip.sampleRate / 100);
  // Repeatable estimate of the last speech frame. WAVs include trailing silence.
  let end = 0;
  for (let i = 0; i < samples.length; i += frame) {
    let power = 0;
    const stop = Math.min(samples.length, i + frame);
    for (let j = i; j < stop; j++) power += samples[j] * samples[j];
    if (power / (stop - i) > 0.003 ** 2) end = stop;
  }
  if (!end) throw Error('Fixture has no voiced frame');
  const clock = performance.now(), start = context.currentTime;
  const source = context.createBufferSource();
  source.buffer = clip;
  source.connect(destination);
  const q = window.study;
  q.start = clock + 100;
  q.speechEnd = q.start + 1000 * end / clip.sampleRate;
  q.fileEnd = q.start + 1000 * clip.duration;
  source.start(start + 0.1);
}

function groupStart(count) {
  let release;
  const ready = new Promise(resolve => { release = resolve; });
  return () => {
    if (--count === 0) release();
    return ready;
  };
}

async function trial(browser, clip, mode, joinGroup) {
  const context = await browser.newContext({permissions:['microphone']});
  const page = await context.newPage();
  let problem, joined = false, stage = 'greeting';
  try {
    await page.route('**/__study/input.wav', r => r.fulfill({ path:clip.file, contentType:'audio/wav' }));
    await page.addInitScript(installCapture);
    await page.goto(urls[mode]);
    await page.getByRole('button', {name:'Начать разговор', exact:true}).click();
    await page.waitForFunction(() => window.study.errors.length || window.study.ended ||
      (window.study.state === 'listening' && window.study.events.some(e => e.name === 'playback.done')),
      null, {timeout:30000});
    if (await page.evaluate(() => window.study.errors.length || window.study.ended)) throw Error('greeting_failed');
    joined = true;
    await joinGroup();
    stage = 'input';
    await page.evaluate(inject);
    stage = 'response';
    await page.waitForFunction(() => {
      const q = window.study, now = performance.now();
      if (q.errors.length || q.ended) return true;
      if (now < q.fileEnd + 1200) return false;
      const final = q.transcripts.at(-1);
      if (!final) return now > q.fileEnd + 9500;
      const has = name => q.events.some(e => e.name === name && e.turnId === final.turnId);
      // Wait until speech was rendered and the provider finished all audio groups.
      return has('audio_end') && has('latency.first_content_audio');
    }, null, {timeout:65000});
  } catch (error) {
    if (!joined) joinGroup();
    problem = stage + '_' + (error.name === 'TimeoutError' ? 'timeout' : 'error');
  }
  try {
    const q = await page.evaluate(() => window.study);
    const end = page.getByRole('button', {name:'Завершить',exact:true});
    if (await end.count()) {
      await end.click({timeout:3000});
      await page.waitForFunction(() => window.study.ended, null, {timeout:1500}).catch(()=>{});
    }
    if (!q?.callId) return {inputSent:false, error:problem || 'no_call_info'};
    const response = await context.request.get(new URL('/api/diagnostics/' + q.callId, urls[mode]).href);
    if (!response.ok()) throw Error('Missing call journal ' + response.status());
    const journal = await response.json();
    const m = journal.models;
    for (const [field, expected] of Object.entries({...profile, preemptiveMode:mode}))
      if (m[field] !== expected) throw Error('Unexpected browser test profile field: ' + field);
    const events = journal.events, select = n => events.filter(e => e.event === n);
    const requests = select('llm.request'), drafts = requests.filter(e => e.detail.status === 'draft');
    const primary = q.events.find(e => e.name === 'playback.started' && e.segmentId >= 0 &&
      q.transcripts.some(t => t.turnId === e.turnId));
    const submitted = q.transcripts.find(t => t.turnId === primary?.turnId);
    const waiting = q.events.find(e => e.name === 'playback.segment_played' && e.segmentId < 0 && e.turnId === primary?.turnId);
    const rounded = value => Number.isFinite(value) ? Math.round(value) : null;
    const firstAt = primary ? primary.at - (primary.delay || 0) : undefined;
    const eligible = select('voice.hypothesis').filter(e => e.detail.stable && e.detail.full &&
      e.detail.phase === 'pause' && e.detail.state === 'listening');
    const leads = eligible.map(h => select('voice.endpoint').find(e => e.detail.utteranceId === h.detail.utteranceId)?.atMs - h.atMs)
      .filter(n => Number.isFinite(n) && n >= 0);
    const normalized = q.transcripts.map(t => t.text.toLowerCase().match(/[\p{L}\p{N}]+/gu)?.join(' ') || '');
    return {inputSent:Number.isFinite(q.start), model:m.llm, voice:m.voice, persona:m.persona,
      endOfSpeechMs:rounded(q.speechEnd - q.start), speechToMainMs:rounded(firstAt - q.speechEnd),
      submitToMainMs:rounded(firstAt - submitted?.at), jevGapMs:rounded(firstAt - waiting?.at),
      acceptedTurns:q.transcripts.length, transcriptHash:hash(JSON.stringify(normalized)),
      firstSubmitVsSpeechEndMs:rounded(q.transcripts[0]?.at - q.speechEnd),
      requests:requests.length, draftRequests:drafts.length, mainRequests:requests.length-drafts.length,
      requestAttempts:requests.map(e=>({turnId:e.detail.turnId,attempt:e.detail.attempt,kind:e.detail.status})),
      retries:requests.filter(e=>e.detail.attempt > 1).length, promotions:select('draft.promote').length,
      discards:select('draft.discard').map(e=>e.detail.reason), skips:select('draft.skip').map(e=>e.detail.reason),
      eligibleLeadMs:leads.length ? Math.max(...leads) : null, dropped:journal.dropped,
      ttsHttpErrors:select('tts.headers').map(e=>Number(e.detail.status)).filter(status=>status >= 400),
      glmFailures:select('llm.failure').map(e=>e.detail.reason),
      error:problem || q.errors.join(',') || null};
  } finally { await context.close(); }
}

async function main() {
  const [corpus, output, repeatArg, widthArg, ...ids] = process.argv.slice(2);
  const repeat = Number(repeatArg), width = Number(widthArg);
  if (!corpus || !output || !Number.isInteger(repeat) || repeat < 1 || ![1,3].includes(width)) throw Error('Expected CORPUS_DIR ROWS.jsonl REPEAT 1|3 [ids]');
  const cases = require('../corpus.json').cases.filter(c => c.expected === 'submit');
  if (ids.some(id => !cases.some(c=>c.id === id))) throw Error('Unknown answer fixture');
  const manifest = JSON.parse(fs.readFileSync(path.join(corpus,'recordings.json'),'utf8'));
  const clips = cases.map((c,index) => {
    const r = manifest.find(r => r.id === c.id), file = path.join(corpus, r.file);
    if (hash(fs.readFileSync(file)) !== r.sha256) throw Error('Fixture hash changed: ' + c.id);
    return { id:c.id,index,file,sha256:r.sha256 };
  }).filter(c => !ids.length || ids.includes(c.id));
  const prior = fs.existsSync(output) ? fs.readFileSync(output,'utf8').trim().split('\n').filter(Boolean).map(JSON.parse) : [];
  const key = r => [r.id,r.sha256,r.repeat,r.width,r.mode].join('/');
  const done = new Set(prior.map(key));
  const browser = await chromium.launch({channel:'chrome',headless:true,args:['--mute-audio','--use-fake-ui-for-media-stream',
    '--disable-background-timer-throttling','--disable-renderer-backgrounding']});
  try {
    for (let i=0;i<clips.length;i+=width) {
      const group = clips.slice(i,i+width);
      if (group.length !== width) throw Error('Concurrent blocks must contain exactly three fixtures');
      const order = (Math.floor(group[0].index/width)+repeat)%2 ? ['off','llm'] : ['llm','off'];
      for (const mode of order) {
        const batch = group.map(clip => ({clip,row:{id:clip.id,sha256:clip.sha256,repeat,width,mode,order:order.join('/')}}));
        if (batch.every(({row})=>done.has(key(row)))) continue;
        if (batch.some(({row})=>done.has(key(row)))) throw Error('Incomplete concurrent arm; use a new block');
        const joinGroup = groupStart(batch.length);
        const rows = await Promise.all(batch.map(async ({clip,row}) => ({...row,...await trial(browser,clip,mode,joinGroup)})));
        fs.appendFileSync(output, rows.map(row => JSON.stringify(row) + '\n').join(''));
        for (const row of rows) {
          console.log(row.id,row.mode,row.speechToMainMs,row.requests,row.promotions,row.error || 'ok');
        }
      }
    }
  } finally { await browser.close(); }
}
main().catch(e=>{ console.error(e.message); process.exitCode=1; });
