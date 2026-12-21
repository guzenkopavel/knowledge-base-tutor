import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import test from 'node:test';
import { readConfig } from '../src/config.ts';
import { loadProject } from '../src/project.ts';

const root=new URL('../../../',import.meta.url);
test('personal project keeps the demo dialogue and explicitly maps every character',async()=>{
  const demo=JSON.parse(await readFile(new URL('projects/voice-demo/project.json',root),'utf8'));
  const personal=JSON.parse(await readFile(new URL('projects/voice-personal/project.json',root),'utf8'));
  const original=personal.personas.map(({characterId,phrasePack,...persona}:{characterId:string;phrasePack?:string})=>({
    ...persona,...(phrasePack?{phrasePack:phrasePack.replace(/^\.\.\/voice-demo\//,'')}:{}),
  }));
  assert.deepEqual(original,demo.personas);
  assert.deepEqual(personal.voices,demo.voices);assert.equal(personal.defaultPersonaId,demo.defaultPersonaId);
  const config=readConfig({VOICE_PROJECT_CONFIG:fileURLToPath(new URL('projects/voice-personal/project.json',root))});
  const loaded=loadProject(config);
  assert.equal(loaded.characterIds.size,loaded.catalog.personas.length);
  assert.equal(loaded.characterIds.get('liora'),loaded.characterIds.get('tatiana'));
  assert.notEqual(loaded.characterIds.get('liora'),loaded.characterIds.get('companion'));
});
