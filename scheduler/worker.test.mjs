import { DatabaseSync } from 'node:sqlite';
import { readFileSync } from 'node:fs';
import assert from 'node:assert/strict';
import worker from './worker.js';

const db = new DatabaseSync(':memory:');
db.exec(readFileSync(new URL('schema.sql', import.meta.url), 'utf8'));
const env = {
  CLOCK: { prepare(sql) {
    const statement = db.prepare(sql);
    return { bind(...args) {
      return { run: () => statement.run(...args), first: () => statement.get(...args) };
    } };
  } },
  CALENDAR_CRON_SECRET: 'test',
  TICK_URL: 'https://example.invalid'
};
const at = 1700000100;
const request = new Request(env.TICK_URL, {
  method: 'POST', headers: { Authorization: 'Bearer test' }, body: JSON.stringify({at})
});
assert.equal((await worker.fetch(request, env)).status, 204);
let calls = 0;
globalThis.fetch = async () => { calls++; return Response.json({ next: null }); };
await worker.scheduled({ scheduledTime: at * 1000 }, env);
assert.equal(calls, 1);
assert.equal(db.prepare('SELECT count(*) AS n FROM wakes').get().n, 0);
console.log('Worker clock test passed.');
