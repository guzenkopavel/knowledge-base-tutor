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
