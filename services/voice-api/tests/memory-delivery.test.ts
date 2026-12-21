import assert from 'node:assert/strict';
import test from 'node:test';
import { MemoryDelivery,type TurnDelivery } from '../src/memory-delivery.ts';
import { prepareMemoryOutput } from '../src/memory-client.ts';

function fixture(){
  const output:TurnDelivery[]=[];
  const delivery=new MemoryDelivery(value=>output.push(value));
  delivery.begin(4,'voice');
  const end=(id:number,text:string)=>{delivery.issued(4,id);delivery.segment(4,id,text);};
  return {delivery,output,end};
}

test('Jev and main reply have independent versions, source references and Unicode offsets',()=>{
  const {delivery:d,output,end}=fixture();
  const reaction=d.display(4,'reaction','Угу.')!;
  const answer=d.display(4,'answer','Да 🙂. Сейчас. Ещё.')!;
  d.shown(3,reaction);d.shown(4,answer);d.shown(4,answer);
  end(-1,'Угу.');end(0,'Да 🙂.');end(1,'Сейчас.');d.issued(4,2);
  assert.ok(d.played(4,-1));assert.ok(d.played(4,1));
  assert.equal(d.played(4,1),false);
  assert.equal(d.played(4,2),false);
  assert.equal(d.played(3,0),false);
  assert.ok(d.played(4,0));
  assert.equal(d.finish(),'Угу. Да 🙂. Сейчас.');
  d.shown(4,reaction);d.finish();assert.equal(output.length,1);
  const items=prepareMemoryOutput('call','app',new Date().toISOString(),output[0]).map(p=>p.data);
  assert.deepEqual(items,[
    {kind:'message',stage:'generated',text:'Угу.'},
    {kind:'delivery',confirmed:'played',prefix_chars:4,targetIndex:0},
    {kind:'message',stage:'generated',text:'Да 🙂. Сейчас. Ещё.'},
    {kind:'delivery',confirmed:'shown',prefix_chars:18,targetIndex:2},
    {kind:'delivery',confirmed:'played',prefix_chars:13,targetIndex:2},
    {kind:'turn_end'},
  ]);
});

test('missing first audio, unissued segment, provider failure or changed words never imply a heard prefix',()=>{
  for(const kind of ['gap','fake','error','changed']){
    const {delivery:d,output,end}=fixture();
    const id=d.display(4,'answer','Главный ответ.')!;
    d.shown(4,id);
    if(kind==='gap')end(1,'ответ.');
    if(kind==='fake')d.segment(4,0,'Главный ответ.');
    if(kind==='changed')end(0,'Другие слова.');
    d.played(4,0);d.played(4,1);
    assert.equal(d.finish(),'');
    assert.equal(output[0].answer?.played,0);
    assert.equal(output[0].answer?.shown,14);
  }
});

test('a local recall can continue only after the whole answer was heard or displayed in its own modality',()=>{
  const {delivery:d,output,end}=fixture();
  const delivered:number[]=[];
  const finish=()=>d.finish('',undefined,id=>delivered.push(id));
  for(const full of [false,true]){
    d.begin(4,'voice',true);
    d.shown(4,d.display(4,'answer','Помню. На сцене.')!);
    end(0,'Помню.');end(1,'На сцене.');
    d.played(4,0);
    if(full)d.played(4,1);
    finish();
    assert.deepEqual(delivered,full?[4]:[]);
  }
  for(const id of [5,6]){
    d.begin(id,'text',true);
    const version=d.display(id,'answer','На сцене.')!;
    if(id===6)d.shown(id,version);
    finish();
  }
  assert.deepEqual(delivered,[4,6]);
  assert.deepEqual(output,[]);
});

test('a question in a voice answer is delivered only when playback reaches its end',()=>{
  const before='Понимаю 🙂.';
  const text='Как всё прошло?';
  const after='Можем обсудить позже.';
  const start=[...(before+' ')].length;
  const end=start+[...text].length;
  const answer=[before,text,after].join(' ');
  for(const played of [0,1,2]){
    const {delivery:d,output,end:segment}=fixture();
    d.question(4,{start,end,text});
    const version=d.display(4,'answer',answer)!;
    d.shown(4,version);
    [before,text,after].forEach((value,i)=>segment(i,value));
    for(let i=0;i<played;i++)d.played(4,i);
    d.finish();
    assert.deepEqual(output[0].question,played===2?{start,end,text,version}:undefined);
  }
});

test('the text question requires display of the registered answer version',()=>{
  const {delivery:d,output}=fixture();
  const text='Когда это было?';
  for(const turn of [5,6]){
    d.begin(turn,'text');
    d.question(turn,{start:0,end:[...text].length,text});
    const version=d.display(turn,'answer',text)!;
    d.shown(turn,turn===5?'wrong-version':version);
    d.finish();
    assert.equal(output.at(-1)?.question?.version,turn===6?version:undefined);
  }
});

test('interruption before transcript, during first segment and just after Jev',()=>{
  const {delivery:d,output,end}=fixture();
  end(-1,'Угу.');d.played(4,-1);d.issued(4,0);
  assert.equal(d.finish('Пока только начало'),'Угу.');
  assert.equal(output[0].answer?.played,0);
  assert.equal(output[0].answer?.shown,0);
  d.begin(5,'text');
  const id=d.display(5,'answer','Первая версия.')!;
  assert.equal(d.finish(),'');
  d.begin(6,'text');
  const next=d.display(6,'answer','Вторая версия.')!;
  d.shown(6,id);d.shown(5,next);
  assert.equal(d.finish(),'');
  d.begin(7,'text');
  d.shown(7,d.display(7,'answer','Показано.')!);
  assert.equal(d.finish(),'Показано.');
  assert.equal(output[3].answer?.played,0);
});
