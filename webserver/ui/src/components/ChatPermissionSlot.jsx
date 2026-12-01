import { useLayoutEffect, useRef } from 'react';
import { chatPermissionSlot } from '../stores/chatPermissionSlotStore.js';

// The place in the chat where the agent's approval ask is drawn (in-chat
// mode). GlobalPermissionContainer stays the single owner of the ask — its
// submit / resolve path — and portals the card in here.
//
// The chat renders this as the LAST entry of its transcript, so the ask is
// part of the conversation: it scrolls with the messages, and the operator
// can scroll up to read what the agent said before asking. It used to float
// over the transcript above the composer and hid the very replies the
// question was about.
export default function ChatPermissionSlot() {
  const ref = useRef(null);
  useLayoutEffect(() => {
    const node = ref.current;
    chatPermissionSlot.attach(node);
    return () => chatPermissionSlot.detach(node);
  }, []);
  return <div id="chat-permission-slot" ref={ref} />;
}
