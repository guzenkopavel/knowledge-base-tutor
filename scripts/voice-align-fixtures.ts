// Explicit paid fixture preparation for the accepted SDD pilot; never run on startup.
import {execFileSync} from 'node:child_process';
import {mkdir,writeFile} from 'node:fs/promises';
import {resolve} from 'node:path';
import {openSpeech,speechInstruction} from '../services/voice-api/src/providers/openrouter.ts';
const directory=resolve(process.argv[2]??'output/playwright/alignment');
const fixtures=[
 {id:'ru',text:'Зимой снег отражает солнечный свет. Отдельные снежинки состоят из маленьких кристаллов льда, а между ними остаётся воздух.'},
 {id:'en',text:'Fresh snow reflects the sunlight. Each snowflake is made of tiny ice crystals, with small pockets of air between them.'},
 {id:'mixed',text:'Сначала проверим backend и WebSocket. Then we can review the API, prepare a pull request и обсудить следующий релиз.'},
];
const key=process.env.OPENROUTER_API_KEY??execFileSync('security',['find-generic-password','-s','local.golos.openrouter','-a','voice-api','-w'],{encoding:'utf8'}).trim();
await mkdir(directory,{recursive:true});
for(const fixture of fixtures){
 const pcm:Buffer[]=[];const model='google/gemini-3.8-flash-lite-tts';
 const speech=await openSpeech({key,model,voice:'Sulafat',url:'https://openrouter.ai/api/v1/audio/speech',
  instruction:speechInstruction(model),signal:AbortSignal.timeout(60000),onAudio:c=>{pcm.push(Buffer.from(c.pcm,'base64'));},onSegmentEnd:()=>{}});
 speech.append(fixture.text);await speech.finish();
 const path=resolve(directory,fixture.id+'.pcm');await writeFile(path,Buffer.concat(pcm));
 execFileSync('ffmpeg',['-hide_banner','-loglevel','error','-y','-f','s16le','-ar','24000','-ac','1','-i',path,'-ar','16000',resolve(directory,fixture.id+'.wav')]);
 console.log(JSON.stringify({id:fixture.id,characters:fixture.text.length,audioMs:Math.round(Buffer.concat(pcm).length/48),usage:'character estimate; provider billed usage not supplied'}));
}
await writeFile(resolve(directory,'manifest.json'),JSON.stringify({voice:'Sulafat',model:'google/gemini-3.8-flash-lite-tts',fixtures},null,2)+'\n');
