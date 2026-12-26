// THE ONE THING THIS READER ADDS TO WHAT GOES OUT. Please read this if you want to know what it sends.
//
// WhatsApp delivers status posts as <status> stanzas and wants a receipt for each one. Baileys 7.0.0-rc14 has no listener
// for them and gives none. WhatsApp then closes the connection again and again, and holds back the chat messages that
// wait behind the status. So we answer each one with sendMessageAck(node), which the library builds as
//
//   <ack class="status" id="..." to="...">
//
// This is a receipt of the protocol. It is NOT a chat message: it holds no text, nobody sees it in a chat, and it does not
// mark the status as viewed. The status itself is dropped and never stored.

/** Does the library answer <status> itself? Then we must not: two receipts for one stanza are a protocol error. */
export function hasStatusListener(ws) {
  try {
    return ws.eventNames().some((name) => typeof name === 'string' && (name === 'CB:status' || name.startsWith('CB:status,')));
  } catch {
    return false; // we cannot tell, and a missing receipt is the worse fault: it holds back every message
  }
}

/** Never throws: a receipt that fails must not stop the reading. The error is not logged, since it can name a person. */
export async function ackStatus(sock, node, warn = () => {}) {
  try {
    await sock.sendMessageAck(node);
    return true;
  } catch {
    warn('a status receipt could not be sent');
    return false;
  }
}

/** Call this right after the socket is made. True if our listener was added. */
export function installStatusAck(sock, warn) {
  if (hasStatusListener(sock.ws)) return false;
  sock.ws.on('CB:status', (node) => { ackStatus(sock, node, warn); });
  return true;
}
