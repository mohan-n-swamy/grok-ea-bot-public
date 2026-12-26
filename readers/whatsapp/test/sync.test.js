// sync.js with a stand-in for the library. Nothing connects to WhatsApp, and all people and numbers are invented.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { EventEmitter } from 'node:events';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { appendPrivate, checkAuth, content, createReader, createStore, MAX_AGE, MAX_TEXT, NEEDS_YOU } from '../src/sync.js';

const NOW = 1_772_440_200;
const ME = '447700900001';
const PRIYA = '447700900002@s.whatsapp.net';
const PRIYA_TOO = '99887766@lid'; // the same person under her other address
const GROUP = '120363000000000001@g.us';
const mode = (file) => fs.statSync(file).mode & 0o777;

function folder(t) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'reader-'));
  t.after(() => fs.rmSync(dir, { recursive: true }));
  return path.join(dir, 'data');
}
const message = (text, { from = PRIYA, id = 'A1', ts = NOW, ...more } = {}) => ({
  key: { remoteJid: from, fromMe: false, id, ...more.key }, messageTimestamp: ts, pushName: more.pushName, message: more.message ?? { conversation: text },
});
const lines = (dir) => fs.readFileSync(path.join(dir, 'messages.jsonl'), 'utf8').split('\n').filter(Boolean).map((l) => JSON.parse(l));

function library() {
  const lib = { socks: [], options: [], acked: [], sent: 0, saved: 0 };
  lib.api = {
    default(options) {
      const sock = { ev: new EventEmitter(), ws: new EventEmitter(), ended: 0, end() { this.ended++; }, sendMessageAck: async (n) => lib.acked.push(n) };
      sock['send' + 'Message'] = () => { lib.sent++; };
      lib.options.push(options);
      lib.socks.push(sock);
      return sock;
    },
    useMultiFileAuthState: async () => ({ state: { creds: { me: { id: `${ME}:7@s.whatsapp.net` } }, keys: {} }, saveCreds: async () => { lib.saved++; } }),
    makeCacheableSignalKeyStore: (keys) => keys,
    fetchLatestWaWebVersion: async () => ({ version: [2, 3000, 9], isLatest: true }),
    fetchLatestBaileysVersion: async () => { throw new Error('not asked'); },
  };
  return lib;
}

async function reader(t, { qr = () => true, dir = folder(t) } = {}) {
  const lib = library();
  const r = { lib, dir, log: [], waits: [], cancelled: [], exits: [], beats: [], clock: 0 };
  r.store = createStore(dir, { now: () => NOW });
  r.reader = createReader({
    baileys: lib.api, auth: path.join(dir, 'auth'), store: r.store, showCode: qr, log: (text) => r.log.push(text),
    finish: (code) => r.exits.push(code), wait: (fn, ms) => r.waits.push([fn, ms]), cancel: (handle) => r.cancelled.push(handle), clock: () => r.clock,
    heartbeat: { open: () => r.beats.push('open'), close: () => r.beats.push('close'), message: (ts) => r.beats.push(ts) },
  });
  await r.reader.start();
  r.emit = (name, event) => lib.socks.at(-1).ev.emit(name, event);
  r.close = (statusCode) => r.emit('connection.update', { connection: 'close', lastDisconnect: { error: { output: { statusCode } } } });
  return r;
}

test('a message becomes one line, for the owner only, without a number', async (t) => {
  const r = await reader(t);
  r.emit('messages.upsert', { messages: [message('Please send the budget.', { pushName: 'Priya Shah' })] });
  const [line] = lines(r.dir);
  assert.deepEqual({ ...line, chat: 0, sender: 0 }, { v: 1, id: 'A1', ts: NOW, chat: 0, group: false, chat_name: 'Priya Shah', from_me: false,
    sender: 0, sender_name: 'Priya Shah', type: 'text', text: 'Please send the budget.' });
  assert.match(line.chat, /^[0-9a-f]{16}$/);
  assert.equal(line.chat, line.sender);
  assert.deepEqual(r.beats, [NOW]);
  for (const name of fs.readdirSync(r.dir)) {
    const file = path.join(r.dir, name);
    if (name === 'auth') { assert.equal(mode(file), 0o700); continue; }
    assert.equal(mode(file), 0o600, name);
    assert.doesNotMatch(fs.readFileSync(file, 'utf8'), /4477009/, name);
  }
  assert.equal(mode(r.dir), 0o700);
});

test('files that others could open are closed to them, and what is there stays', (t) => {
  const dir = folder(t);
  fs.mkdirSync(path.join(dir, 'auth'), { recursive: true, mode: 0o755 });
  fs.writeFileSync(path.join(dir, 'auth', 'creds.json'), '{}', { mode: 0o644 });
  fs.writeFileSync(path.join(dir, 'messages.jsonl'), '{"cut": ', { mode: 0o644 });
  const store = createStore(dir, { now: () => NOW });
  checkAuth(path.join(dir, 'auth'));
  store.add([message('one')]);
  assert.deepEqual(['', 'auth', 'auth/creds.json', 'messages.jsonl'].map((f) => mode(path.join(dir, f))), [0o700, 0o700, 0o600, 0o600]);
  const [cut, one, end] = fs.readFileSync(path.join(dir, 'messages.jsonl'), 'utf8').split('\n');
  assert.deepEqual([cut, JSON.parse(one).text, end], ['{"cut": ', 'one', '']); // a crash in the middle costs one line and not two
});

test('links and odd files are refused', (t) => {
  const dir = folder(t);
  const real = path.join(path.dirname(dir), 'real');
  fs.mkdirSync(real);
  fs.writeFileSync(path.join(real, 'file'), 'keep');
  fs.symlinkSync(real, dir);
  assert.throws(() => createStore(dir), /is a link/);
  fs.unlinkSync(dir);
  for (const name of ['messages.jsonl', 'key', 'names.json']) {
    fs.mkdirSync(dir);
    fs.symlinkSync(path.join(real, 'file'), path.join(dir, name));
    assert.throws(() => createStore(dir), { code: 'ELOOP' }, name);
    fs.rmSync(dir, { recursive: true });
  }
  fs.mkdirSync(path.join(dir, 'messages.jsonl'), { recursive: true });
  assert.throws(() => createStore(dir));
  fs.mkdirSync(path.join(dir, 'auth'));
  fs.symlinkSync(path.join(real, 'file'), path.join(dir, 'auth', 'creds.json'));
  assert.throws(() => checkAuth(path.join(dir, 'auth')), /holds a link/);
  assert.throws(() => appendPrivate('/dev/null', 'x'), /not a file of yours/);
  assert.equal(fs.readFileSync(path.join(real, 'file'), 'utf8'), 'keep');
});

test('nothing about a person is logged, also when things go wrong', async (t) => {
  const r = await reader(t);
  r.emit('connection.update', { connection: 'open' });
  r.emit('messaging-history.set', { contacts: [{ id: PRIYA, name: 'Priya Shah' }], chats: [], messages: [message('zebra')] });
  r.emit('messages.upsert', { messages: [message('zebra', { id: 'A2' })] });
  r.close(428);
  r.store.add = () => { throw Object.assign(new Error(`zebra ${PRIYA}`), { code: 'ENOSPC' }); };
  await r.waits[0][0]();
  r.emit('messages.upsert', { messages: [message('zebra')] });
  assert.match(r.log.join('\n'), /Older messages kept: 1[^]*\(428\)[^]*could not be written \(ENOSPC\)/);
  assert.doesNotMatch(r.log.join('\n'), /zebra|Priya|\d{6}|@/);
  assert.deepEqual(r.exits, [1]); // a message that cannot be kept is lost, so it does not go on
});

test('it connects without being seen, and never has a message to send again', async (t) => {
  const { lib } = await reader(t);
  const [o] = lib.options;
  assert.deepEqual([o.markOnlineOnConnect, o.syncFullHistory, o.logger.level, o.version], [false, false, 'silent', [2, 3000, 9]]);
  assert.equal(o.logger.child({}).level, 'silent');
  assert.equal(await o.getMessage({ id: 'A1' }), undefined);
  assert.deepEqual(['status@broadcast', 'x@newsletter', PRIYA, undefined].map(o.shouldIgnoreJid), [true, true, false, false]);
});

test('all it sends is the receipt for a status', async (t) => {
  const { lib, emit, dir } = await reader(t);
  lib.socks[0].ws.emit('CB:status', { tag: 'status', attrs: { id: 'S1' } });
  emit('messages.upsert', { messages: [message('a status', { from: 'status@broadcast' }), message('Please answer', { id: 'A3' })] });
  await new Promise(setImmediate);
  assert.deepEqual([lib.acked.length, lib.sent, lines(dir).map((l) => l.text)], [1, 0, ['Please answer']]);
});

test('what is kept and what is not', (t) => {
  const store = createStore(folder(t), { now: () => NOW });
  const kept = (m) => store.add([m]).length;
  assert.equal(kept(message('x', { ts: { toString: () => String(NOW) } })), 1); // a Long
  assert.equal(kept(message('x', { ts: NOW - MAX_AGE - 1 })), 0);
  for (const from of ['x@newsletter', '5@broadcast', undefined, null, 'nonsense']) assert.equal(kept({ ...message('x'), key: { remoteJid: from, id: 'A' } }), 0);
  for (const odd of [undefined, {}, { key: {} }, message('x', { ts: null }), message('x', { id: '' })]) assert.equal(kept(odd), 0);
  assert.equal(store.add([message('y'.repeat(MAX_TEXT + 5))])[0].text.length, MAX_TEXT);
});

test('kinds of message', () => {
  const view = { viewOnceMessage: { message: { imageMessage: { caption: 'secret' } } } };
  for (const [m, wanted] of [
    [{ conversation: 'a' }, ['text', 'a']], [{ extendedTextMessage: { text: 'b' } }, ['text', 'b']],
    [{ imageMessage: { caption: 'c' } }, ['image', 'c']], [{ documentMessage: { fileName: 'd.pdf' } }, ['document', 'd.pdf']],
    [{ audioMessage: {} }, ['audio', null]], [{ stickerMessage: {} }, ['sticker', null]], [view, ['other', null]],
    [{ ephemeralMessage: { message: { conversation: 'e' } } }, ['text', 'e']],
    [{ documentWithCaptionMessage: { message: { documentMessage: { caption: 'f' } } } }, ['document', 'f']],
    [{ reactionMessage: {} }, null], [{ protocolMessage: {} }, null], [{ senderKeyDistributionMessage: {} }, null], [null, null], [undefined, null],
  ]) assert.deepEqual(content(m), wanted);
});

test('names: your address book wins, both addresses share it, and a number is no name', (t) => {
  const dir = folder(t);
  const store = createStore(dir, { now: () => NOW });
  store.add([message('x', { pushName: 'pri', key: { remoteJidAlt: PRIYA_TOO } })]);
  assert.equal(store.nameOf(PRIYA_TOO), 'pri');
  store.remember([PRIYA, PRIYA_TOO, undefined], 'Priya Shah', true);
  store.add([message('x', { pushName: 'pri' })]);
  store.remember([PRIYA], '+44∙∙∙∙02', true);
  assert.equal(store.nameOf('447700900002:12@s.whatsapp.net'), 'Priya Shah'); // from any of her devices
  store.saveNames();
  assert.equal(createStore(dir).nameOf(PRIYA_TOO), 'Priya Shah');
});

test('in a group and from yourself, your own name is not given to anybody else', async (t) => {
  const r = await reader(t);
  r.emit('groups.upsert', [{ id: GROUP, subject: 'Lease' }]);
  r.emit('messages.upsert', { messages: [
    message('a', { from: GROUP, pushName: 'Bob', key: { participant: PRIYA } }),
    message('b', { from: GROUP, id: 'A2', pushName: 'Alex Doe', key: { participant: `${ME}@s.whatsapp.net`, fromMe: true } }),
    message('c', { id: 'A3', pushName: 'Alex Doe', key: { fromMe: true } })] });
  assert.deepEqual(lines(r.dir).map((l) => [l.group, l.chat_name, l.from_me, l.sender_name]),
    [[true, 'Lease', false, 'Bob'], [true, 'Lease', true, null], [false, 'Bob', true, null]]);
  assert.deepEqual(r.beats, [NOW]); // what you send yourself proves nothing
});

test('it connects again, slower each time, until it holds', async (t) => {
  const r = await reader(t);
  for (let n = 0; n < 9; n++) {
    r.emit('connection.update', { connection: 'open' }); // opens and closes at once: that is not holding
    r.close(428);
    await r.waits.at(-1)[0]();
  }
  assert.deepEqual(r.waits.map(([, ms]) => ms / 1000), [2, 4, 8, 16, 32, 64, 128, 256, 300]);
  r.emit('connection.update', { connection: 'open' });
  r.clock += 61_000;
  r.close(428);
  assert.equal(r.waits.at(-1)[1], 2000);
  assert.deepEqual([r.exits, r.beats.at(-1)], [[], 'close']);
});

test('a second close schedules no second attempt, also while the first one is connecting', async (t) => {
  const r = await reader(t);
  r.close(428);
  r.close(428);
  assert.equal(r.waits.length, 1);
  const connecting = r.waits[0][0]();
  r.close(428); // the old socket again, before there is a new one
  await connecting;
  assert.deepEqual([r.waits.length, r.lib.socks.length], [1, 2]);
});

test('a close from an old connection is ignored', async (t) => {
  const r = await reader(t);
  r.close(428);
  await r.waits[0][0]();
  r.emit('connection.update', { connection: 'open' });
  const beats = r.beats.length;
  for (const statusCode of [428, 401]) r.lib.socks[0].ev.emit('connection.update', { connection: 'close', lastDisconnect: { error: { output: { statusCode } } } });
  assert.deepEqual([r.waits.length, r.exits, r.beats.length], [1, [], beats]);
});

test('stop cancels the pending attempt', async (t) => {
  const r = await reader(t);
  r.close(428);
  r.reader.stop(0, 'Stopped.');
  assert.deepEqual(r.cancelled, [1]); // the stand-in gives the number of the attempt as its handle
  await r.waits[0][0]();
  assert.equal(r.lib.socks.length, 1);
});

test('a damaged names file is started over, and odd entries are left out', (t) => {
  for (const text of ['null', '[]', '5', '"x"', 'true', '[["a", ["B", true]]]', '{']) {
    const dir = folder(t);
    createStore(dir);
    fs.writeFileSync(path.join(dir, 'names.json'), text);
    const store = createStore(dir, { now: () => NOW });
    assert.equal(store.add([message('x', { pushName: 'Priya' })])[0].sender_name, 'Priya', text);
  }
  const dir = folder(t);
  const code = createStore(dir).code(PRIYA);
  for (const entry of [[123, true], 'Priya', null, ['Priya'], ['Priya', 'yes'], {}]) {
    fs.writeFileSync(path.join(dir, 'names.json'), JSON.stringify({ [code]: entry, other: ['Bob', true] }));
    const store = createStore(dir, { now: () => NOW });
    assert.equal(store.nameOf(PRIYA), null, JSON.stringify(entry));
    assert.equal(store.add([message('x')])[0].sender_name, null);
  }
});

test('it stops for good when trying again would not help', async (t) => {
  for (const code of [401, 403, 440]) {
    const r = await reader(t);
    r.close(code);
    assert.deepEqual([r.exits, r.waits, r.beats.at(-1)], [[NEEDS_YOU], [], 'close']);
    assert.ok(fs.existsSync(path.join(r.dir, 'auth'))); // it never deletes the sign-in
  }
});

test('the code to scan is only shown to a person', async (t) => {
  const seen = [];
  const r = await reader(t, { qr: (code) => { seen.push(code); return false; } });
  r.emit('connection.update', { qr: 'zebra-code' });
  assert.deepEqual([seen, r.exits], [['zebra-code'], [NEEDS_YOU]]);
  assert.doesNotMatch(r.log.join(), /zebra/);
});

test('after the end nothing is written and nothing starts again', async (t) => {
  const r = await reader(t);
  r.reader.stop(0, 'Stopped.');
  r.reader.stop(1);
  r.emit('messages.upsert', { messages: [message('late')] });
  r.close(428);
  assert.deepEqual([r.exits, r.waits, lines(r.dir), r.lib.socks[0].ended], [[0], [], [], 1]);
});

test('without the library, the program says what to do and touches nothing', (t) => {
  const dir = folder(t);
  fs.mkdirSync(path.join(path.dirname(dir), 'src'));
  const src = fileURLToPath(new URL('../src/', import.meta.url));
  for (const name of fs.readdirSync(src)) fs.copyFileSync(path.join(src, name), path.join(path.dirname(dir), 'src', name));
  fs.writeFileSync(path.join(path.dirname(dir), 'package.json'), '{"type":"module"}');
  const run = (TURIYA_WHATSAPP_DIR) => spawnSync(process.execPath, [path.join(path.dirname(dir), 'src', 'sync.js')], { env: { TURIYA_WHATSAPP_DIR, HOME: dir }, encoding: 'utf8' });
  const r = run(dir);
  assert.deepEqual([r.status, r.stdout], [NEEDS_YOU, '']);
  assert.match(r.stderr, /npm ci --ignore-scripts/);
  assert.equal(fs.existsSync(dir), false);
  assert.match(run('relative').stderr, /full path/);
});
