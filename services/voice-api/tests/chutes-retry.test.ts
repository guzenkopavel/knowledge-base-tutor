import test, { type TestContext } from 'node:test';
import assert from 'node:assert/strict';
import { CloudChatClient } from '../src/providers/cloud-chat.ts';
import { cloudReply } from '../src/providers/cloud-reply.ts';
import type { TraceDetail } from '../src/diagnostics.ts';

const client = new CloudChatClient('Chutes', 'test', 'glm');
const stream = (text: string, done: boolean) => new Response(
  'data: ' + JSON.stringify({choices:[{delta:{content:text}}]}) + '\n\n' +
  (done ? 'data: {"choices":[{"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n' : ''),
  {headers:{'Content-Type':'text/event-stream'}});

function fixture(t: TestContext, responses: Response[]) {
  const bodies: string[] = [], events: {name:string; detail?:TraceDetail}[] = [], groups: string[] = [];
  t.mock.method(globalThis, 'fetch', async (_url: string, init: RequestInit) => {
    bodies.push(String(init.body));
    const response = responses.shift();
    assert.ok(response, 'unexpected extra request');
    return response;
  });
  const cancel = new AbortController();
  const run = (abortDuringBackoff = false, streaming = true) => cloudReply(client, [{role:'user',content:'Вопрос'}],
    {id:2,signal:cancel.signal}, 3000, (name, detail) => {
      events.push({name, detail});
      if (abortDuringBackoff && name === 'llm.retry') cancel.abort();
    }, streaming ? group => groups.push(group) : undefined);
  return {run, bodies, events, groups};
}

test('retry discards the partial sentence and reuses the exact request once', async t => {
  const f = fixture(t, [stream('Обрывок', false), stream('Новый ответ.', true)]);
  assert.equal((await f.run()).content, 'Новый ответ.');
  assert.deepEqual(f.groups, ['Новый ответ.']);
  assert.equal(f.bodies.length, 2);
  const requests = f.events.filter(e => e.name === 'llm.request');
  assert.deepEqual(requests.map(e => e.detail?.attempt), [1, 2]);
  assert.ok(requests.every(e => e.detail?.status === 'main'));
  assert.equal(f.bodies[0], f.bodies[1]);
  assert.equal(f.events.find(e => e.name === 'llm.retry')?.detail?.reason, 'incomplete_stream');
});

test('whole-response Chutes retries a transient HTTP failure once', async t => {
  const f = fixture(t, [new Response(null,{status:503}), Response.json({choices:[{message:{content:'Ответ.'},finish_reason:'stop'}]})]);
  assert.equal((await f.run(false, false)).content,'Ответ.');
  assert.equal(f.bodies.length,2);
});

for (const [label, response] of [
  ['permanent credentials error', new Response(null,{status:401})],
  ['rate limit longer than remaining budget', new Response(null,{status:429,headers:{'Retry-After':'60'}})],
  ['a committed first sentence', stream('Слышно. Хвост', false)],
  ['provider content filter', new Response('data: {"choices":[{"finish_reason":"content_filter"}]}\n\n',
    {headers:{'Content-Type':'text/event-stream'}})],
] as const) {
  test('no retry after ' + label, async t => {
    const f = fixture(t, [response]);
    await assert.rejects(f.run());
    assert.equal(f.bodies.length, 1);
    assert.ok(!f.events.some(e => e.name === 'llm.retry'));
  });
}

test('a second failure ends the turn, and cancellation during backoff stops a pending retry', async t => {
  const fail = () => new Response(null,{status:502});
  const f = fixture(t, [fail(), fail(), fail()]);
  await assert.rejects(f.run());
  assert.deepEqual(f.events.filter(e => e.name === 'llm.failure').map(e => e.detail?.attempt), [1,2]);
  await assert.rejects(f.run(true));
  assert.equal(f.bodies.length, 3);
  assert.equal(f.events.filter(e => e.name === 'llm.request').length, f.bodies.length);
});

test('a discarded draft counts the request sent before its first token', async t => {
  const controller = new AbortController();
  const requests: TraceDetail[] = [];
  let sent = 0;
  t.mock.method(globalThis, 'fetch', async () => {
    sent++;
    controller.abort();
    throw controller.signal.reason;
  });
  const run = () => cloudReply(client, [{role:'user', content:'Вопрос'}],
    {id:0, signal:controller.signal}, 3000, (event, detail) => {
      if (event === 'llm.request' && detail) requests.push(detail);
    }, () => {});
  await assert.rejects(run());
  await assert.rejects(run()); // Already cancelled before dispatch.
  assert.equal(sent, 1);
  assert.deepEqual(requests, [{turnId:0, attempt:1, status:'draft'}]);
});
