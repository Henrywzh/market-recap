// The cron Worker that starts the refresh on time.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { jobAt, dispatch } from '../../workers/dispatch/src/index.js';

const at = (iso) => Date.parse(iso);
const editionAt = (ms) => jobAt(ms)?.inputs.edition ?? null;

test('each cron firing stands for an edition only at 16:20 or 18:35 in New York', () => {
  // Summer (EDT, UTC-4): 20:20 and 22:35 UTC.
  assert.equal(editionAt(at('2026-10-08T20:20:00Z')), 'close');
  assert.equal(editionAt(at('2026-10-08T21:20:00Z')), null);
  assert.equal(editionAt(at('2026-10-08T22:35:00Z')), 'evening');
  assert.equal(editionAt(at('2026-10-08T23:35:00Z')), null);
  // Winter (EST, UTC-5): 21:20 and 23:35 UTC.
  assert.equal(editionAt(at('2026-12-08T20:20:00Z')), null);
  assert.equal(editionAt(at('2026-12-08T21:20:00Z')), 'close');
  assert.equal(editionAt(at('2026-12-08T23:35:00Z')), 'evening');
});

test('a dispatch names the edition, retries a server error and stops at a refusal', async () => {
  const env = { REPO: 'o/r', GITHUB_TOKEN: 't' };
  const calls = [];
  const answers = [503, 204];
  const ok = await dispatch(env, jobAt(at('2026-12-08T21:20:00Z')), async (url, init) => {
    calls.push([url, JSON.parse(init.body)]);
    return new Response(null, { status: answers.shift() });
  });
  assert.equal(ok.ok, true);
  assert.equal(calls.length, 2);
  assert.equal(calls[0][0], 'https://api.github.com/repos/o/r/actions/workflows/refresh.yml/dispatches');
  assert.deepEqual(calls[0][1], { ref: 'main', inputs: { deploy: 'true', edition: 'close' } });
  let tries = 0;
  const refused = await dispatch(env, jobAt(at('2026-12-08T23:35:00Z')), async () => { tries += 1; return new Response('Bad credentials', { status: 401 }); });
  assert.equal(refused.status, 401);
  assert.equal(tries, 1);
});

test('the gamma snapshot is dispatched at 07:40 and 08:40 in New York, before the open, all year', async () => {
  const fired = (day) => ['11:40', '12:40', '13:40'].map((t) => jobAt(at(`${day}T${t}:00Z`))?.inputs.kind ?? null);
  assert.deepEqual(fired('2026-10-08'), ['gamma', 'gamma', null]);   // EDT
  assert.deepEqual(fired('2026-12-08'), [null, 'gamma', 'gamma']);   // EST
  let call;
  await dispatch({ REPO: 'o/r', GITHUB_TOKEN: 't' }, jobAt(at('2026-12-08T12:40:00Z')), async (url, init) => {
    call = [url, JSON.parse(init.body)];
    return new Response(null, { status: 204 });
  });
  assert.equal(call[0], 'https://api.github.com/repos/o/r/actions/workflows/snapshots.yml/dispatches');
  assert.deepEqual(call[1], { ref: 'main', inputs: { kind: 'gamma' } });
});

test('POSITIONING is rebuilt at 09:00 in New York, after the gamma snapshot', () => {
  const inputs = (iso) => jobAt(at(iso))?.inputs ?? null;
  const rebuild = { deploy: 'true', mode: 'panels', panels: 'positioning' };
  assert.deepEqual(inputs('2026-10-08T13:00:00Z'), rebuild);   // EDT
  assert.equal(inputs('2026-10-08T14:00:00Z'), null);
  assert.deepEqual(inputs('2026-12-08T14:00:00Z'), rebuild);   // EST
  assert.equal(inputs('2026-12-08T13:00:00Z'), null);
});
