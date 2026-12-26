import {existsSync} from 'node:fs';
import {warmVoice} from '../../services/voice-api/src/providers/course-warm.ts';
import {speakerFactory} from '../../services/voice-api/src/course-speaker.ts';
import {courseServer} from '../../services/voice-api/src/course-call.ts';
import {courseChannel} from '../../services/voice-api/src/course-channel.ts';
const origin=process.env.COURSES_ORIGIN??'http://127.0.0.1:18650';
const inputToken=process.env.VOICE_INPUT_TOKEN;
if(!inputToken||inputToken.length<16)throw Error('VOICE_INPUT_TOKEN required');
const port=Number(process.env.COURSES_VOICE_PORT??18562);
if(!Number.isInteger(port)||port<1||port>65535)throw Error('Invalid course voice port');
const ingress=courseChannel(process.env.COURSE_SERVER??origin,process.env.COURSES_VOICE_SECRET??'');
const binary='.venv/bin/course-synth';
const synth=process.env.COURSES_LIVE_DIALOGUE==='1'&&existsSync(binary)?warmVoice(binary):undefined;
const pilot=process.env.COURSES_TTS_PILOT==='synthetic'&&process.env.COURSES_LIVE_DIALOGUE==='1'
  ?await (await import('../../services/voice-api/src/providers/course-pilot.ts')).startPilot(process.env.COURSES_TTS_DIRECTORY??'')
  :undefined;
const server=courseServer({port,origin,pilot:pilot?.calls,liveSynth:synth?.synthesize,inputToken,speaker:speakerFactory(".venv/cv-speaker/voice.onnx"),
  ingress,liveIngress:process.env.COURSES_LIVE_DIALOGUE==='1'?ingress:undefined,
  inputUrl:'ws://127.0.0.1:'+(process.env.VOICE_INPUT_PORT??'18564')});
server.once('listening',()=>console.log('Course voice ready on 127.0.0.1:'+port));
server.once('close',()=>{synth?.close();void pilot?.close();});

if (process.env.COURSE_VOICE_TIMINGS === '1') {
  let last = performance.now()
  const clock = setInterval(() => {
    const now = performance.now()
    if (now - last > 120) console.info('voice_loop_ms', Math.round(now - last), Date.now())
    last = now
  }, 40)
  clock.unref()
  server.once('close', () => clearInterval(clock))
}
