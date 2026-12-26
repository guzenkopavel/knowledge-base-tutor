import test from 'node:test';
import assert from 'node:assert/strict';
import { TurnGate, splitSentences } from '../src/turn.ts';
test('starting a new answer aborts the old turn and rejects late audio', () => {
  const gate = new TurnGate(); const old = gate.begin(); const current = gate.begin();
  assert.equal(old.signal.aborted,true); assert.equal(gate.isActive(old.id),false);
  assert.equal(gate.isActive(current.id),true);
  gate.cancel(); assert.equal(current.signal.aborted,true); assert.equal(gate.isActive(current.id),false);
});
test('sentence segmentation keeps times and decimal fares together', () => {
  assert.deepEqual(splitSentences('Рейс в 14:30, цена 450.50 рублей. Есть пять мест!'), ['Рейс в 14:30, цена 450.50 рублей.','Есть пять мест!']);
});

test('a delayed or repeated cancellation cannot release the next output', () => {
  const gate = new TurnGate();
  const old = gate.begin();
  let next: ReturnType<TurnGate['begin']> | undefined;
  old.signal.addEventListener('abort', () => { next = gate.begin(); });
  assert.equal(gate.cancel(old.id), old.id);
  assert.ok(next);
  assert.equal(gate.cancel(old.id), 0);
  assert.ok(gate.isActive(next.id));
  assert.equal(gate.cancel(next.id), next.id);
  assert.equal(gate.cancel(), 0);
});

test('replacing an output keeps its replacement active if the old abort handler calls stop', () => {
  const gate = new TurnGate();
  const old = gate.begin();
  old.signal.addEventListener('abort', () => { assert.equal(gate.cancel(old.id), 0); });
  const next = gate.begin();
  assert.ok(gate.isActive(next.id));
});
