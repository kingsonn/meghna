import assert from 'node:assert/strict';
import test from 'node:test';
import { speechChunks } from '../src/lib/speechChunks.ts';

test('long confirmations retain all products within the speech API limit', () => {
  const lines = Array.from({ length: 60 }, (_, i) => `चाय ${i} 2 packet ₹20.50`);
  const text = lines.join(', ');
  const chunks = speechChunks(text);
  assert.ok(chunks.length > 1);
  assert.ok(chunks.every(part => part.length <= 400 && part.length > 0));
  assert.equal(chunks.join(' '), text);
});

test('exact boundary and long unbroken labels', () => {
  const exact = 'x'.repeat(400);
  assert.deepEqual(speechChunks(exact), [exact]);
  const long = 'x'.repeat(399) + '🍵'.repeat(220);
  const parts = speechChunks(long);
  assert.ok(parts.every(part => part.isWellFormed() && part.length <= 400));
  assert.equal(parts.join(''), long);
});
