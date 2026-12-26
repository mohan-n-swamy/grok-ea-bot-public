// version.js, status-ack.js and heartbeat.js. No network, and the library is not needed.
import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import { test } from 'node:test';
import { createHeartbeat } from '../src/heartbeat.js';
import { ackStatus, hasStatusListener, installStatusAck } from '../src/status-ack.js';
import { chooseVersion } from '../src/version.js';

const web = [2, 3000, 2];
const repo = [2, 3000, 1];
const good = (version) => async () => ({ version, isLatest: true });

test('version: the web page comes first, then the repo, then the library', async () => {
  let asked = 0;
  const askRepo = async () => { asked++; return { version: repo, isLatest: true }; };
  assert.deepEqual(await chooseVersion({ askWeb: good(web), askRepo }), { version: web, source: 'web.whatsapp.com' });
  assert.equal(asked, 0);
  for (const askWeb of [undefined, async () => { throw new Error('404'); }, () => { throw new Error('at once'); },
    async () => ({ version: web, isLatest: false }), good([2, 3000]), good('2.3000.1'), good([2, -1, 3]), async () => null]) {
    assert.deepEqual(await chooseVersion({ askWeb, askRepo }), { version: repo, source: 'the library repo' });
  }
  assert.deepEqual(await chooseVersion(), { version: undefined, source: 'the library itself' });
});

test('version: a request that hangs is given up', async () => {
  const hangs = () => new Promise(() => {});
  assert.equal((await chooseVersion({ askWeb: hangs, askRepo: good(repo), timeoutMs: 10 })).source, 'the library repo');
  assert.equal((await chooseVersion({ askWeb: hangs, askRepo: hangs, timeoutMs: 10 })).version, undefined);
});

test('status receipt: one for each status, with the stanza as it came', async () => {
  const sent = [];
  const sock = { ws: new EventEmitter(), sendMessageAck: async (node) => { sent.push(node); } };
  assert.equal(installStatusAck(sock), true);
  assert.equal(installStatusAck(sock), false); // ours is there now, and two receipts would be an error
  const node = { tag: 'status', attrs: { id: 'S1', from: 'x' } };
  sock.ws.emit('CB:status', node);
  await new Promise(setImmediate);
  assert.deepEqual(sent, [node]);
});

test('status receipt: left to the library if it has a listener', () => {
  for (const name of ['CB:status', 'CB:status,type:x']) {
    const ws = new EventEmitter().on(name, () => {});
    assert.equal(hasStatusListener(ws), true);
    assert.equal(installStatusAck({ ws }), false);
    assert.equal(ws.listenerCount(name), 1);
  }
  assert.equal(hasStatusListener(new EventEmitter().on('CB:statusx', () => {})), false);
  assert.equal(hasStatusListener({}), false);
});

test('status receipt: a fault never throws, and the warning holds nothing of it', async () => {
  const warned = [];
  const node = { attrs: { from: '447700900123@s.whatsapp.net' } };
  const refuse = () => { throw new Error('447700900123 refused'); };
  for (const sendMessageAck of [refuse, async () => refuse(), undefined]) {
    assert.equal(await ackStatus({ sendMessageAck }, node, (text) => warned.push(text)), false);
  }
  assert.equal(warned.length, 3);
  assert.doesNotMatch(warned.join(), /4477/);
});

function beat(start = 1_000_000, file = null, more = {}) {
  const t = { now: start, file, ticks: [], cleared: 0, warned: [] };
  t.heart = createHeartbeat({
    read: () => { if (t.file === null) throw new Error('ENOENT'); return t.file; },
    write: (text) => { t.file = text; },
    now: () => t.now, setTimer: (fn) => t.ticks.push(fn), clearTimer: () => { t.cleared++; }, warn: (w) => t.warned.push(w), ...more,
  });
  t.said = () => JSON.parse(t.file);
  return t;
}

test('heartbeat: written at the start and at each tick, and never after the close', () => {
  const t = beat();
  assert.equal(t.file, null);
  t.heart.open();
  assert.deepEqual([t.said().state, t.said().ts, t.heart.isRunning()], ['open', 1_000_000, true]);
  t.now += 60;
  t.ticks[0]();
  assert.equal(t.said().ts, 1_000_060);
  t.now += 60;
  t.heart.close();
  assert.deepEqual([t.said().ts, t.cleared, t.heart.isRunning()], [1_000_060, 1, false]); // so it gets old
});

test('heartbeat: opening again takes the place of the old timer', () => {
  const t = beat();
  t.heart.open();
  t.heart.open();
  assert.deepEqual([t.ticks.length, t.cleared], [2, 1]);
});

test('heartbeat: quiet when no message was sent to you for a day', () => {
  const t = beat();
  t.heart.open();
  t.now += 86_401;
  t.ticks[0]();
  assert.equal(t.said().state, 'quiet');
  t.heart.message(999_000); // an old one that trickles in proves nothing
  t.ticks[0]();
  assert.equal(t.said().state, 'quiet');
  t.heart.message(t.now);
  t.ticks[0]();
  assert.equal(t.said().state, 'open');
  t.heart.message(t.now + 9_999_999); // a time to come counts as now
  assert.equal((t.ticks[0](), t.said().last_message), t.now);
  for (const odd of [NaN, '5', null, -1, 1.5]) t.heart.message(odd);
  assert.equal((t.ticks[0](), t.said().last_message), t.now);
});

test('heartbeat: starting again does not hide that nothing comes in', () => {
  const first = beat();
  first.heart.open();
  const second = beat(1_000_000 + 86_401, first.file);
  second.heart.open();
  assert.equal(second.said().state, 'quiet');
  for (const damaged of ['{', 'null', '{"last_message":"x"}']) {
    const t = beat(5_000_000, damaged);
    t.heart.open();
    assert.equal(t.said().state, 'open');
  }
});

test('heartbeat: a disk fault is said once and does not throw', () => {
  const t = beat(1, null, { write: () => { throw new Error('ENOSPC /home/somebody'); } });
  t.heart.open();
  t.ticks[0]();
  assert.deepEqual(t.warned, ['the health file could not be written']);
});
