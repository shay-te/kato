import { useEffect, useState } from 'react';
import { createPubSub } from './pubsub.js';

// Where the in-chat approval ask is drawn: the ``#chat-permission-slot`` the
// chat pane renders as the last entry of its transcript (``ChatPermissionSlot``).
//
// A store, not a ``document.getElementById`` lookup. The slot moves: it is
// part of the transcript while the chat is shown, and sits above the agent
// setup panel while an agent tab whose CLI is missing is shown instead. A
// looked-up node goes stale the moment it moves (the portal then writes into
// a DETACHED element and the ask vanishes while the agent is still blocked
// waiting for it), and a lookup only runs when its owner happens to
// re-render. Announcing the node on mount and unmount makes the owner hear
// every move.
let slot = null;
const pubsub = createPubSub(() => slot);

export const chatPermissionSlot = {
  attach(node) {
    if (!node || slot === node) { return; }
    slot = node;
    pubsub.emit();
  },
  // Only the node that is current can clear it: a slot unmounting after its
  // replacement already attached must not take the new one down with it.
  detach(node) {
    if (!node || slot !== node) { return; }
    slot = null;
    pubsub.emit();
  },
  current() { return slot; },
  subscribe: pubsub.subscribe,
};

export function useChatPermissionSlot() {
  const [node, setNode] = useState(() => slot);
  useEffect(() => chatPermissionSlot.subscribe(setNode), []);
  return node;
}
