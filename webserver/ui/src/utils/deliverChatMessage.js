import { postChatMessage } from '../api.js';
import { BUBBLE_KIND } from '../constants/bubbleKind.js';
import { ENTRY_SOURCE } from '../constants/entrySource.js';

// What the confirmation bubble says. "delivered" means WRITTEN TO THE
// AGENT'S STDIN — not read, and not acted on. Idle, those are the same
// thing. MID-TURN they are not: the CLI picks the message up on its next
// pump, and a second one sent before that pump supersedes the first. Two
// bubbles both saying "delivered" while only the last one changed anything is
// kato over-claiming.
export function deliveredTextFor(midTurn, agentName) {
  if (!midTurn) { return '✓ delivered'; }
  return `✓ sent mid-turn — ${agentName} reads it on its next pump; `
    + 'a newer message can supersede it';
}

// Send ``text`` to a chat and show what became of it in its transcript.
// False when it did not go, so the composer keeps the operator's draft.
export async function deliverChatMessage({
  stream, chatId, text, images = [], backend = '', agentName, fromKato = false,
}) {
  const note = (entry) => {
    stream.appendLocalEvent({ source: ENTRY_SOURCE.LOCAL, ...entry });
  };
  note({
    kind: fromKato ? BUBBLE_KIND.SYSTEM : BUBBLE_KIND.USER,
    text: fromKato ? `↻ ${text}` : text,
    // What was actually SENT, whatever the bubble looks like — the replay
    // of this prompt is matched against it (see echoTextOf), or it would
    // come back rendered as the operator's own message.
    echoText: text,
    imageCount: images.length,
    // Drawn as thumbnails under the prompt (the CLI does not echo the
    // message back; after a reload the transcript's copy is drawn instead).
    // Memory only: the stream cache is never written to browser storage.
    images: fromKato ? [] : images,
  });
  // Sampled BEFORE ``markTurnBusy`` flips it — afterwards every send looks
  // mid-turn, including the idle one that just started the turn.
  const midTurn = !!stream.turnInFlight;
  stream.markTurnBusy(true);
  const result = await postChatMessage(chatId, text, images, backend);
  if (!result.ok) {
    note({
      kind: BUBBLE_KIND.ERROR,
      text: `send failed: ${result.error}`,
      ...(result.chatHistoryGone ? { historyGoneFor: backend } : {}),
    });
    stream.markTurnBusy(false);
    return false;
  }
  if (result.body?.status === 'spawned') {
    note({ kind: BUBBLE_KIND.SYSTEM, text: `✓ resumed — spawning ${agentName}…` });
    stream.reconnect();
  } else {
    note({ kind: BUBBLE_KIND.SYSTEM, text: deliveredTextFor(midTurn, agentName) });
  }
  return true;
}
