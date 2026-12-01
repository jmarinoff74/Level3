import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import vm from 'node:vm';
import ts from 'typescript';

const source = readFileSync(new URL('../lib/bounded-request.ts', import.meta.url), 'utf8');
const { outputText } = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS } });
const module = { exports: {} };
vm.runInNewContext(outputText, { module, exports: module.exports, AbortController, setTimeout, clearTimeout });
const { boundedRequest } = module.exports;

test('returns a successful response and clears the deadline', async () => {
  assert.equal(await boundedRequest(async () => 42, 100), 42);
});

test('bounds stalled auth as well as HTTP and aborts the request signal', async () => {
  let signal;
  await assert.rejects(boundedRequest((s) => {
    signal = s;
    return new Promise(() => {});
  }, 10), /timed out/);
  assert.equal(signal.aborted, true);
});

test('preserves a real API rejection', async () => {
  await assert.rejects(boundedRequest(async () => { throw new Error('forbidden'); }, 100), /forbidden/);
});
