// Which version of WhatsApp Web to say we are.
//
// WhatsApp refuses a connection that names an old version (error 405), and the version inside the library gets old. So
// ask WhatsApp's own web page first, then the library's repo, and else leave it to the library. These two requests carry
// nothing about you. Each has a time limit, so one that hangs cannot stop the reader from starting.
export const TIMEOUT_MS = 8_000;

const valid = (v) => Array.isArray(v) && v.length === 3 && v.every((n) => Number.isInteger(n) && n >= 0);

async function attempt(ask, ms) {
  let timer;
  const late = new Promise((resolve) => { timer = setTimeout(resolve, ms, null); });
  try {
    const found = await Promise.race([ask(), late]);
    // On any fault the library answers with its own old version and isLatest: false. That is no answer.
    return found?.isLatest === true && valid(found.version) ? [...found.version] : null;
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}

/** { version, source }. The version is undefined if neither place answered. Never throws. */
export async function chooseVersion({ askWeb, askRepo, timeoutMs = TIMEOUT_MS } = {}) {
  for (const [source, ask] of [['web.whatsapp.com', askWeb], ['the library repo', askRepo]]) {
    const version = typeof ask === 'function' ? await attempt(ask, timeoutMs) : null;
    if (version) return { version, source };
  }
  return { version: undefined, source: 'the library itself' };
}
