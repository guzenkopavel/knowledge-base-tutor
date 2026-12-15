import test from 'node:test';
import assert from 'node:assert/strict';
import { readConfig } from '../src/config.ts';
import { loadProject } from '../src/project.ts';
import { ttsProvider } from '../src/providers/tts.ts';
import { createVoiceRuntime, requiresSpokenInterruption } from '../src/voice-runtime.ts';

const demoPath = decodeURIComponent(new URL('../../../projects/voice-demo/project.json', import.meta.url).pathname);
const config = readConfig({ VOICE_PROJECT_CONFIG: demoPath, STT_PROVIDER: 'grok', LLM_PROVIDER: 'openrouter',
  OPENROUTER_LLM_MODEL: 'z-ai/glm-5.3-flash', VOICE_LIORA_RESPONSIVE: '1' });
const project = loadProject(config);

test('voice runtime keeps each existing persona and mode on its compatible path', () => {
  const liora = project.configs.get('liora')!;
  const tatiana = project.configs.get('tatiana')!;
  const sulafat = project.configs.get('sulafat')!;
  const profile = (c: typeof config, mode: 'voice'|'text') => createVoiceRuntime(c, ttsProvider(c), mode, c.VOICE_BEHAVIOR!);

  const lioraVoice = profile(liora, 'voice');
  assert.equal(lioraVoice.responsiveLiora, true);
  assert.equal(lioraVoice.replyFormat, 'compact');
  assert.equal(lioraVoice.selectsDelivery, true);
  assert.equal(lioraVoice.speechBehavior, liora.VOICE_BEHAVIOR);
  assert.equal(requiresSpokenInterruption(liora, ttsProvider(liora).capabilities), true);

  const lioraText = profile(liora, 'text');
  assert.equal(lioraText.responsiveLiora, false);
  assert.equal(lioraText.selectsDelivery, false);
  assert.equal(lioraText.replyFormat, true);

  const tatianaVoice = profile(tatiana, 'voice');
  assert.equal(tatianaVoice.usesVoxtralDelivery, true);
  assert.equal(tatianaVoice.responsiveLiora, false);
  assert.equal(tatianaVoice.selectsDelivery, true);
  assert.equal(tatianaVoice.speechBehavior, tatiana.VOICE_BEHAVIOR);
  assert.equal(requiresSpokenInterruption(tatiana, ttsProvider(tatiana).capabilities), true);

  const sulafatVoice = profile(sulafat, 'voice');
  assert.equal(sulafatVoice.usesVoxtralDelivery, false);
  assert.equal(sulafatVoice.responsiveLiora, false);
  assert.equal(sulafatVoice.selectsDelivery, true);
  assert.equal(requiresSpokenInterruption(sulafat, ttsProvider(sulafat).capabilities), false);

  const localModel = {...liora, LLM_PROVIDER:'ollama' as const};
  assert.equal(profile(localModel, 'voice').selectsDelivery, false);
  assert.equal(profile(localModel, 'voice').replyFormat, true);
});
