// health.json: proof that the reader is connected right now. `turiya-assistant doctor` looks at it.
//
//   {"version":1,"state":"open","ts":1772440200,"last_message":1772440100}
//
// It is written when the connection opens and each minute while it is open. When the connection closes, nothing is
// written, so the time in it gets old. That also shows a reader that hangs or was killed, which could not say so itself.
//
// An open connection does not prove that messages come in. So if no message from somebody else has come for a day, the
// state is "quiet". What counts is when a message was sent and not when it arrived: old ones can trickle in while the new
// ones are held back. Times are whole seconds since 1970. There is no name, number or text in this file.

export const EVERY_MS = 60_000;
export const QUIET_AFTER = 24 * 3600; // seconds

const second = (value) => (Number.isInteger(value) && value > 0 ? value : null);

/** `read` gives the text of the file as it is now, or throws. `write` replaces it. */
export function createHeartbeat({
  read, write: save, everyMs = EVERY_MS, quietAfter = QUIET_AFTER, now = () => Math.floor(Date.now() / 1000), warn = () => {},
  setTimer = setInterval, clearTimer = clearInterval,
}) {
  let timer = null;
  let last = null;  // when the newest message from somebody else was sent
  let opened = null; // the clock starts here if there was no message yet
  let warned = false;
  try { // so that starting again does not hide that nothing comes in
    const old = JSON.parse(read());
    last = second(old.last_message);
    opened = second(old.first_open);
  } catch { /* the first start */ }

  function write() {
    const ts = now();
    const state = ts - Math.max(last ?? 0, opened ?? 0) > quietAfter ? 'quiet' : 'open';
    try {
      save(`${JSON.stringify({ version: 1, state, ts, last_message: last, first_open: opened })}\n`);
      warned = false;
    } catch {
      if (!warned) warn('the health file could not be written');
      warned = true;
    }
  }
  function stop() {
    if (timer !== null) clearTimer(timer);
    timer = null;
  }
  return {
    open() {
      stop();
      opened ??= now();
      write();
      timer = setTimer(write, everyMs);
      timer?.unref?.();
    },
    /** Somebody else's message was stored. `ts` is when it was sent. */
    message(ts) {
      if (second(ts)) last = Math.max(last ?? 0, Math.min(ts, now()));
    },
    close: stop,
    isRunning: () => timer !== null,
  };
}
