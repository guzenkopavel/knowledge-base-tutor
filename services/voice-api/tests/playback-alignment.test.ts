import test from 'node:test';import assert from 'node:assert/strict';
import {once} from 'node:events';import {WebSocketServer} from 'ws';
import {alignPlayback} from '../src/playback-alignment.ts';

for(const bad of ['identity','unheard','foreign-prefix','unknown-field','disconnect'])test('optional alignment safely rejects '+bad,async t=>{
 const server=new WebSocketServer({host:'127.0.0.1',port:0});await once(server,'listening');
 t.after(()=>{for(const socket of server.clients)socket.terminate();server.close();});
 server.on('connection',socket=>socket.once('message',raw=>{
  const h=JSON.parse(raw.toString());
  const result={v:1,type:'alignment',callId:h.callId,turnId:h.turnId,segmentId:h.segmentId,revision:h.revision,status:'aligned',prefix:'Снег',boundaryMs:100};
  if(bad==='identity')result.revision++;
  if(bad==='unheard')result.boundaryMs=2000;
  if(bad==='foreign-prefix')result.prefix='Дождь';
  if(bad==='disconnect'){socket.close();return;}
  socket.send(JSON.stringify({...result,...(bad==='unknown-field'?{extra:1}:{})}));
 }));
 const address=server.address();assert.ok(address&&typeof address==='object');
 const r=await alignPlayback('ws://127.0.0.1:'+address.port,'test',{callId:'a',turnId:2,segmentId:0,revision:1,pcm:Buffer.alloc(64000),rate:16000,played:16000,text:'Снег белый.'},new AbortController().signal);
 assert.equal(r.status,'unsupported');
});
