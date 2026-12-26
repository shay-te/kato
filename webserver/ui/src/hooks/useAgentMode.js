import { useCallback, useEffect, useRef, useState } from 'react';
import { fetchSessionAgentMode, setSessionAgentMode } from '../api.js';
import { toastResult } from '../stores/toastStore.js';

// A chat's agent mode (Plan, Auto, …). ``heldByTag`` is the ticket tag that
// started the task in its mode ('' when none). Re-read at every turn boundary:
// the hold is kato's reading of the ticket, and the tag can change while the
// chat is open.
export function useAgentMode(chatId, stream) {
  const [mode, setMode] = useState('');
  const [heldByTag, setHeldByTag] = useState('');
  const refresh = useCallback(() => {
    if (!chatId) { setMode(''); setHeldByTag(''); return undefined; }
    let current = true;
    fetchSessionAgentMode(chatId)
      .then((result) => {
        if (!current) { return; }
        setMode(String((result && result.mode) || ''));
        setHeldByTag(String((result && result.held_by_tag) || ''));
      })
      .catch(() => {});
    return () => { current = false; };
  }, [chatId]);
  useEffect(() => refresh(), [refresh, stream.turnInFlight]);

  const reconnectRef = useRef(stream.reconnect);
  reconnectRef.current = stream.reconnect;
  const change = useCallback(async (picked) => {
    const next = String(picked ?? '');
    setMode(next);
    const result = await setSessionAgentMode(chatId, next);
    if (!result || result.ok !== false) {
      // The change ended the agent's process, and kato restarts one that was
      // working. The page stops listening when a process ends: listen again.
      if (result?.body?.session_stopped) { reconnectRef.current(); }
      return;
    }
    // Refused. Put the picker back where the server left it, and say why.
    // (The planning tag does NOT refuse a pick: it only sets the starting
    // mode, and yields to whatever the operator picks.)
    refresh();
    toastResult({
      kind: 'error',
      title: 'Agent mode not changed',
      message: (result.body && result.body.error) || result.error || 'could not reach kato',
      taskId: chatId,
    });
  }, [chatId, refresh]);

  return { mode, heldByTag, change, refresh };
}
