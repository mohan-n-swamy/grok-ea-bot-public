// Reads your WhatsApp chats as a linked device, and adds each message as one line to messages.jsonl on this computer.
//
// UNOFFICIAL: WhatsApp does not support this, and your account could be restricted or banned. Read
// docs/WHATSAPP-SETUP.md before you start it.
//
// It sends no chat message, marks nothing as read and does not show you as online. What goes out is what the protocol
// needs: receipts (see status-ack.js), and requests to send again what could not be read.
//
// Everything is in one folder, ~/.local/share/turiya-whatsapp or TURIYA_WHATSAPP_DIR, with mode 0700 and files 0600:
//   auth/            the sign-in. Whoever has it can read your chats, so never copy or share it
//   messages.jsonl   the chats, for `turiya-assistant`
//   names.json       what people and groups are called
//   health.json      see heartbeat.js
//   key              turns a phone number into a code that only fits this folder, so no number is written with the chats
//
// Nothing about a person is ever logged: no text, name, number or address. That is why no error is printed as it is.
import { createHmac, randomBytes } from 'node:crypto';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { createHeartbeat } from './heartbeat.js';
import { installStatusAck } from './status-ack.js';
import { chooseVersion } from './version.js';

export const MAX_TEXT = 10_000;
export const MAX_NAME = 100;
export const MAX_AGE = 90 * 86_400; // seconds. When you link, WhatsApp sends old messages too, and older ones are not kept
export const FIRST_WAIT_MS = 2_000;
export const LONGEST_WAIT_MS = 300_000;
export const NEEDS_YOU = 3; // the exit code when starting again would not help
const STOP = new Map([ // the reasons to close after which we must not connect again
  [401, 'This device is no longer linked. Move the auth folder away, and start the reader in a terminal to link it again.'],
  [403, 'WhatsApp refused this account. Look at WhatsApp on your phone before you try again.'],
  [440, 'Another program uses the same sign-in. Run only one reader for each folder.'],
]);

// Files: never through a link, and for you only.

const mine = (info) => info.uid === process.getuid();

export function privateFolder(folder) {
  fs.mkdirSync(folder, { recursive: true, mode: 0o700 });
  const info = fs.lstatSync(folder);
  if (!info.isDirectory() || !mine(info)) throw new Error(`${folder} is a link, or is not a folder of yours`);
  fs.chmodSync(folder, 0o700);
  return folder;
}

function openPrivate(file, flags) {
  const { O_NOFOLLOW, O_NONBLOCK } = fs.constants; // without waiting if it is a pipe
  const fd = fs.openSync(file, flags | O_NOFOLLOW | O_NONBLOCK, 0o600);
  try {
    const info = fs.fstatSync(fd);
    if (!info.isFile() || !mine(info)) throw new Error(`${file} is not a file of yours`);
    fs.fchmodSync(fd, 0o600);
    return fd;
  } catch (err) {
    fs.closeSync(fd);
    throw err;
  }
}

export function readPrivate(file) {
  const fd = openPrivate(file, fs.constants.O_RDONLY);
  try { return fs.readFileSync(fd, 'utf8'); } finally { fs.closeSync(fd); }
}

/** Adds to the end, all in one write. What is there already is never changed. */
export function appendPrivate(file, text) {
  const { O_RDWR, O_APPEND, O_CREAT } = fs.constants;
  const fd = openPrivate(file, O_RDWR | O_APPEND | O_CREAT);
  try {
    const { size } = fs.fstatSync(fd);
    const end = Buffer.alloc(1);
    if (size && fs.readSync(fd, end, 0, 1, size - 1) && end.toString() !== '\n') text = `\n${text}`; // cut short by a crash
    fs.writeFileSync(fd, text);
  } finally { fs.closeSync(fd); }
}

export function replacePrivate(file, text) {
  const tmp = `${file}.${randomBytes(6).toString('hex')}.tmp`;
  try {
    fs.writeFileSync(tmp, text, { flag: 'wx', mode: 0o600 });
    fs.renameSync(tmp, file); // a link at this place is replaced and not followed
  } catch (err) {
    fs.rmSync(tmp, { force: true });
    throw err;
  }
}

/** The sign-in files: the library opens them by itself, so look at them first. */
export function checkAuth(folder) {
  for (const name of fs.readdirSync(privateFolder(folder))) {
    const file = path.join(folder, name);
    const info = fs.lstatSync(file);
    if (!info.isFile() || !mine(info)) throw new Error(`${folder} holds a link, or something that is not a file of yours`);
    fs.chmodSync(file, 0o600);
  }
  return folder;
}

// Chats

/** People and groups. Not status posts, channels or broadcast lists. */
export const isChat = (jid) => typeof jid === 'string' && /@(s\.whatsapp\.net|lid|hosted|hosted\.lid|g\.us)$/.test(jid);
const isGroup = (jid) => jid.endsWith('@g.us');
const bare = (jid) => jid.replace(/[:_]\d+(?=@)/, ''); // without the number of the device

const WRAPPERS = ['ephemeralMessage', 'documentWithCaptionMessage'];
/** What is inside a disappearing message. One that may be seen once stays closed: its sender does not expect a copy. */
export function unwrap(message) {
  for (let n = 0; n < 5; n++) {
    const wrapper = WRAPPERS.find((key) => message?.[key]?.message);
    if (!wrapper) break;
    message = message[wrapper].message;
  }
  return message;
}

const QUIET_KINDS = ['reactionMessage', 'encReactionMessage', 'protocolMessage', 'pollUpdateMessage', 'pinInChatMessage', 'keepInChatMessage'];
const NOT_CONTENT = ['messageContextInfo', 'senderKeyDistributionMessage'];
/** [type, text], or null if there is nothing to keep. */
export function content(message) {
  const m = unwrap(message);
  if (!m) return null;
  if (m.conversation) return ['text', m.conversation];
  if (m.extendedTextMessage) return ['text', m.extendedTextMessage.text];
  if (m.imageMessage) return ['image', m.imageMessage.caption];
  if (m.videoMessage) return ['video', m.videoMessage.caption];
  if (m.documentMessage) return ['document', m.documentMessage.caption || m.documentMessage.fileName];
  if (m.audioMessage) return ['audio', null];
  if (m.stickerMessage) return ['sticker', null];
  if (QUIET_KINDS.some((key) => m[key])) return null;
  return Object.keys(m).some((key) => m[key] && !NOT_CONTENT.includes(key)) ? ['other', null] : null;
}

export function createStore(folder, { now = () => Math.floor(Date.now() / 1000) } = {}) {
  privateFolder(folder);
  const file = (name) => path.join(folder, name);
  let key;
  try { key = readPrivate(file('key')); } catch (err) {
    if (err.code !== 'ENOENT') throw err;
    replacePrivate(file('key'), key = randomBytes(32).toString('hex'));
  }
  let names = new Map(); // code -> [name, true if it is from your address book]
  const pair = ([, v]) => Array.isArray(v) && v.length === 2 && typeof v[0] === 'string' && typeof v[1] === 'boolean';
  try {
    const saved = JSON.parse(readPrivate(file('names.json')));
    if (saved && typeof saved === 'object' && !Array.isArray(saved)) names = new Map(Object.entries(saved).filter(pair));
  } catch (err) {
    if (err.code !== 'ENOENT' && !(err instanceof SyntaxError)) throw err;
  }
  appendPrivate(file('messages.jsonl'), ''); // it is there from the start, so that setup can find it
  let changed = false;

  const code = (jid) => createHmac('sha256', key).update(bare(jid)).digest('hex').slice(0, 16);
  const nameOf = (jid) => (jid ? names.get(code(jid))?.[0] ?? null : null);
  /** One person can have two addresses. A name from your address book wins over the one that people give themselves. */
  function remember(jids, name, saved = false) {
    if (typeof name !== 'string' || !/\p{L}/u.test(name)) return; // WhatsApp also gives a masked number as a name
    for (const jid of jids.filter(isChat)) {
      const old = names.get(code(jid));
      if ((old?.[1] && !saved) || (old?.[0] === name.slice(0, MAX_NAME) && old[1] === saved)) continue;
      names.set(code(jid), [name.slice(0, MAX_NAME), saved]);
      changed = true;
    }
  }
  function record(m) {
    const { remoteJid: chat, remoteJidAlt, participant, participantAlt, fromMe, id } = m?.key ?? {};
    const ts = Number(String(m?.messageTimestamp)); // the library gives a number or a Long
    const found = isChat(chat) && content(m.message);
    if (!found || !id || !Number.isSafeInteger(ts) || ts <= 0 || ts < now() - MAX_AGE) return null;
    const group = isGroup(chat);
    const sender = fromMe ? null : group ? participant : chat;
    if (!fromMe) remember(group ? [participant, participantAlt] : [chat, remoteJidAlt], m.pushName);
    const [type, text] = found;
    return {
      v: 1, id: String(id).slice(0, 200), ts, chat: code(chat), group, chat_name: nameOf(chat), from_me: !!fromMe,
      sender: sender ? code(sender) : null, sender_name: nameOf(sender), type,
      text: typeof text === 'string' ? text.slice(0, MAX_TEXT) : null,
    };
  }
  return {
    remember, nameOf, code,
    /** Keeps these messages, and gives back what was written. Throws if they could not be written. */
    add(messages) {
      const records = messages.map(record).filter(Boolean);
      if (records.length) appendPrivate(file('messages.jsonl'), records.map((r) => `${JSON.stringify(r)}\n`).join(''));
      return records;
    },
    saveNames() {
      if (changed) replacePrivate(file('names.json'), `${JSON.stringify(Object.fromEntries(names))}\n`);
      changed = false;
    },
  };
}

// The connection

// The library logs addresses and message keys, so it gets a logger that says nothing.
const nothing = () => {};
const silent = { level: 'silent', trace: nothing, debug: nothing, info: nothing, warn: nothing, error: nothing, fatal: nothing, child: () => silent };
const reason = (err) => (typeof err?.code === 'string' ? err.code : err?.name ?? 'an unknown error'); // never its message

/** `baileys` is the library, or a stand-in for a test. `finish(exitCode)` ends the program. */
export function createReader({ baileys, auth, store, heartbeat, showCode, log, finish, wait = setTimeout, cancel = clearTimeout, clock = Date.now }) {
  let sock = null;
  let stopped = false;
  let pause = FIRST_WAIT_MS;
  let openedAt = null;
  let generation = 0; // only the newest connection that has not closed yet is listened to about its state
  let retry = null;   // the one pending attempt to connect again

  function stop(exitCode, why) {
    if (stopped) return;
    stopped = true;
    if (retry !== null) cancel(retry);
    retry = null;
    heartbeat.close();
    if (why) log(why);
    try { sock?.end(undefined); } catch { /* it is closed already */ }
    finish(exitCode);
  }

  /** A message that is not written is lost, because WhatsApp counts it as delivered. So a fault here ends the program. */
  const keep = (work) => (event) => {
    if (stopped) return;
    try {
      work(event);
      store.saveNames();
    } catch (err) {
      stop(1, `The chats could not be written (${reason(err)}).`);
    }
  };
  const people = (list) => {
    for (const c of list ?? []) {
      const jids = [c.id, c.lid, c.phoneNumber];
      if (c.name) store.remember(jids, c.name, true);
      else store.remember(jids, c.notify || c.verifiedName);
    }
  };
  const groups = (list) => { for (const g of list ?? []) store.remember([g.id], g.name || g.subject, true); };

  function closed(error) {
    const status = error?.output?.statusCode;
    heartbeat.close();
    if (STOP.has(status)) return stop(NEEDS_YOU, STOP.get(status));
    if (openedAt !== null && clock() - openedAt > 60_000) pause = FIRST_WAIT_MS;
    openedAt = null;
    if (retry !== null) return;
    log(`The connection closed (${Number.isInteger(status) ? status : 'no code'}). Trying again in ${pause / 1000} seconds.`);
    retry = wait(() => { retry = null; return start(); }, pause);
    pause = Math.min(pause * 2, LONGEST_WAIT_MS); // hammering would not help, and could look like abuse
  }

  async function start() {
    if (stopped) return;
    try {
      await connect();
    } catch (err) {
      stop(1, `The reader could not start (${reason(err)}).`);
    }
  }

  async function connect() {
    const { state, saveCreds } = await baileys.useMultiFileAuthState(checkAuth(auth));
    const { version, source } = await chooseVersion({ askWeb: () => baileys.fetchLatestWaWebVersion(), askRepo: () => baileys.fetchLatestBaileysVersion() });
    if (stopped) return;
    log(`WhatsApp Web version from ${source}`);
    sock = baileys.default({
      ...(version ? { version } : {}),
      auth: { creds: state.creds, keys: baileys.makeCacheableSignalKeyStore(state.keys, silent) },
      logger: silent,
      markOnlineOnConnect: false,
      syncFullHistory: false,
      generateHighQualityLinkPreview: false,
      getMessage: async () => undefined, // it is asked for a message to send again, and we never have one
      shouldIgnoreJid: (jid) => jid === 'status@broadcast' || !!jid?.endsWith('@newsletter'),
    });
    installStatusAck(sock, log);
    const mine = ++generation;
    sock.ev.on('creds.update', () => saveCreds().catch((err) => stop(1, `The sign-in could not be saved (${reason(err)}).`)));
    sock.ev.on('connection.update', ({ connection, lastDisconnect, qr }) => {
      if (stopped || mine !== generation) return;
      if (qr && !showCode(qr)) return stop(NEEDS_YOU, 'Not linked yet. Start the reader once in a terminal, to see the code to scan.');
      if (connection === 'open') {
        openedAt = clock();
        heartbeat.open();
        log('Connected. Reading only.');
      }
      if (connection === 'close') {
        generation++;
        closed(lastDisconnect?.error);
      }
    });
    sock.ev.on('contacts.upsert', keep(people));
    sock.ev.on('contacts.update', keep(people));
    sock.ev.on('chats.upsert', keep((chats) => groups(chats.filter((c) => isChat(c.id) && isGroup(c.id)))));
    sock.ev.on('groups.upsert', keep(groups));
    sock.ev.on('groups.update', keep(groups));
    sock.ev.on('messaging-history.set', keep(({ contacts, chats, messages }) => {
      people(contacts);
      groups((chats ?? []).filter((c) => isChat(c.id) && isGroup(c.id)));
      const kept = store.add(messages ?? []);
      if (kept.length) log(`Older messages kept: ${kept.length}`);
    }));
    sock.ev.on('messages.upsert', keep(({ messages }) => {
      for (const r of store.add(messages ?? [])) if (!r.from_me && r.type !== 'other') heartbeat.message(r.ts);
    }));
  }
  return { start, stop };
}

async function main() {
  const log = (text) => process.stderr.write(`${text}\n`);
  // The library's encryption part prints keys and addresses with console.log. Nothing of ours uses the console.
  for (const name of Object.keys(console)) if (typeof console[name] === 'function') console[name] = nothing;
  process.umask(0o077); // for the files that the library writes
  for (const event of ['uncaughtException', 'unhandledRejection']) {
    process.on(event, (err) => { log(`The reader stopped (${reason(err)}).`); process.exit(1); });
  }
  const folder = process.env.TURIYA_WHATSAPP_DIR || path.join(os.homedir(), '.local', 'share', 'turiya-whatsapp');
  if (!path.isAbsolute(folder)) { log('TURIYA_WHATSAPP_DIR must be a full path.'); process.exit(NEEDS_YOU); }

  let baileys, qrcode;
  try {
    [baileys, { default: qrcode }] = await Promise.all([import('@whiskeysockets/baileys'), import('qrcode-terminal')]);
  } catch (err) {
    log(`The WhatsApp library is not there (${reason(err)}). Run "npm ci --ignore-scripts" in this folder first.`);
    process.exit(NEEDS_YOU);
  }
  const auth = path.join(folder, 'auth');
  let store;
  try {
    store = createStore(folder);
    checkAuth(auth);
  } catch (err) {
    log(err.code ? `${folder} cannot be used (${err.code}).` : err.message); // our own words, with a path and no more
    process.exit(NEEDS_YOU);
  }
  const health = path.join(folder, 'health.json');
  const reader = createReader({
    baileys, store, log, auth,
    heartbeat: createHeartbeat({ read: () => readPrivate(health), write: (text) => replacePrivate(health, text), warn: log }),
    showCode(code) { // it gives access to your chats, so it goes to a person at a terminal and never into a log file
      if (!process.stdout.isTTY) return false;
      qrcode.generate(code, { small: true }, (picture) => process.stdout.write(
        `\nOn your phone: WhatsApp > Settings > Linked devices > Link a device. Then scan this:\n\n${picture}\n`));
      return true;
    },
    finish: (exitCode) => setTimeout(() => process.exit(exitCode), 500), // time for the sign-in files to be written
  });
  log(`Chats go to ${path.join(folder, 'messages.jsonl')}`);
  for (const signal of ['SIGINT', 'SIGTERM']) process.on(signal, () => reader.stop(0, 'Stopped.'));
  await reader.start();
}

if (process.argv[1] && import.meta.url === pathToFileURL(fs.realpathSync(process.argv[1])).href) await main();
