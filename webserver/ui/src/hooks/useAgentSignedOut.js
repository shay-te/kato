import { useCallback, useEffect, useState } from 'react';
import { fetchQuickStartChecks } from '../api.js';

// Is this agent installed and saying it is NOT signed in? (Claude Code and
// Grok can say; for the others kato cannot tell, which is never "signed out".)
//
// Asked once when ``needed`` turns on (or the agent changes), and again when
// the window comes back while signed out — a sign-in done in a terminal clears
// it. Never polled. A question that fails says nothing: a guess is never
// "signed out". ``loginCommand`` is the agent's own sign-in (``grok login``).
export function useAgentSignedOut(agent, needed = true) {
  const [answer, setAnswer] = useState({ agent: '', signedOut: false, loginCommand: '' });
  const asking = needed && !!agent;

  const check = useCallback(async () => {
    if (!agent) { return; }
    try {
      const status = (await fetchQuickStartChecks(agent))?.agent;
      setAnswer({
        agent,
        signedOut: status?.installed === true && status.logged_in === false,
        loginCommand: String(status?.login_command || ''),
      });
    } catch {
      // Could not ask: say nothing.
    }
  }, [agent]);

  useEffect(() => {
    if (asking) { check(); }
  }, [asking, check]);

  const current = answer.agent === agent;
  const signedOut = asking && current && answer.signedOut;
  useEffect(() => {
    if (!signedOut) { return undefined; }
    const askAgain = () => {
      if (document.visibilityState === 'visible') { check(); }
    };
    window.addEventListener('focus', askAgain);
    document.addEventListener('visibilitychange', askAgain);
    return () => {
      window.removeEventListener('focus', askAgain);
      document.removeEventListener('visibilitychange', askAgain);
    };
  }, [signedOut, check]);

  return { signedOut, loginCommand: current ? answer.loginCommand : '', check };
}
