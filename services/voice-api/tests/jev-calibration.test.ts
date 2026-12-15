import assert from 'node:assert/strict';
import test from 'node:test';
import {baseline} from '../../../scripts/jev-calibrate.ts';
import {TurnSummary} from '../src/turn-summary.ts';

function controls(series:number,route:string){
  const summary=new TurnSummary();
  const inputs=[];
  for(let i=1;i<=6;i++){
    inputs.push({key:series+'-'+i});
    const ids={turnId:i,utteranceId:i};
    const start=i*2000;
    const log=(event:string,time:number)=>summary.record('server',event,ids,start+time);
    summary.record('server','voice.endpoint',{...ids,reason:'smart_turn'},start-1);
    log('dialogue.submit',0);
    summary.record('server','jev.timing',{...ids,route,status:'uncalibrated',mode:'shadow',load:1},start+10);
    log('llm.first_content',300);log('llm.first_group',350);log('tts.prepared',370);
    summary.record('server','answer.model',{...ids,answerModel:'glm'},start+400);
    log('tts.first_pcm',900+i);log('tts.first_pcm',1450);
    summary.record('server','audio.first_chunk',{...ids,segmentId:0},start+930);
    summary.record('browser','playback.started',{...ids,segmentId:0,measurementDelayMs:0,uncertaintyMs:20,sinceEndMs:1400},start+1040);
    log('dialogue.complete',1900);
  }
  return {inputs,summary:summary.snapshot()};
}

test('frozen control uses first PCM and submission route independently of winner',()=>{
  const a=controls(1,'parallel'),b=controls(2,'reasoner');
  const r=a.summary.turns[0];
  assert.equal(r.at['llm.first_group']-r.at['llm.first_content'],50);
  assert.deepEqual(baseline([a,b]),['parallel','reasoner'].map(route=>({
    stage:'submit',route,load:1,samplesMs:[901,902,903,904,905,906]
  })));
  assert.throws(()=>baseline([a,a]),/repeated/);
  b.summary.dropped=1;
  assert.throws(()=>baseline([b]),/six/);
});

test('no forecast for a mixed or incomplete calibration group',()=>{
  for(const change of [{load:3},{timingMode:'active'},{timing:'ready'},{outcome:'failed'},
    {reason:'watchdog'},{missing:'no_playback'},{submissionRoute:'parallel'},{at:{}}]){
    const b=controls(2,'reasoner');
    Object.assign(b.summary.turns[0],change);
    assert.throws(()=>baseline([b]),/six valid/);
  }
});
