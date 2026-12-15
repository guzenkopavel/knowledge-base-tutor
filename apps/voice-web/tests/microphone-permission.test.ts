import test from 'node:test';import assert from 'node:assert/strict';
import {requestMicrophoneAccess,microphoneFailure,readMicrophonePermission} from '../src/microphone-permission.ts';
test('permission check does not open the microphone and supports browsers without permission query',async()=>{
 assert.equal(await readMicrophonePermission({} as Navigator,true),'unknown');
 assert.equal(await readMicrophonePermission({} as Navigator,false),'insecure');
});
test('microphone test releases the device after granting permission',async()=>{
 let stopped=0;const n={mediaDevices:{getUserMedia:async()=>({getTracks:()=>[{stop:()=>stopped++}]})}} as unknown as Navigator;
 assert.equal(await requestMicrophoneAccess(n,true),'granted');assert.equal(stopped,1);
});
test('denial, missing device and busy device have distinct recovery statuses',async()=>{
 for(const [name,status] of [['NotAllowedError','denied'],['NotFoundError','missing'],['NotReadableError','busy']]){
  const error=new DOMException('capture failed',name);assert.equal(microphoneFailure(error),status);
  const n={mediaDevices:{getUserMedia:async()=>{throw error;}}} as unknown as Navigator;assert.equal(await requestMicrophoneAccess(n,true),status);
 }
});
