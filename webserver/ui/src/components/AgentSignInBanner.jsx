import { useAgentSignedOut } from '../hooks/useAgentSignedOut.js';
import { signedOutText } from '../utils/quickStart.js';
import ClaudeSignIn from './ClaudeSignIn.jsx';

// Quick start lets the operator start kato before signing in ("sign in
// later"). Later is HERE: while the agent in front — the tab on screen, else
// the agent new tasks start on — is installed and says it is signed out,
// kato's main screen says so. Claude Code's sign-in runs from here; Grok's is
// its own command (``grok login``), named here to run in a terminal.
export default function AgentSignInBanner({ agent }) {
  const { signedOut, loginCommand, check } = useAgentSignedOut(agent, !!agent);
  if (!signedOut) { return null; }
  const body = agent === 'claude' ? (
    <ClaudeSignIn
      note="Claude Code is not signed in — its chats cannot answer until you sign in."
      onChanged={check}
    />
  ) : (
    <>
      <p className="quick-start-note">{signedOutText(agent, loginCommand)}</p>
      <div>
        <button type="button" className="setup-wizard-btn" onClick={check}>I signed in — check again</button>
      </div>
    </>
  );
  return (
    <div className="kato-version-banner kato-version-banner--warn agent-sign-in-banner" role="alert">
      <span className="kato-version-banner__icon" aria-hidden="true">!</span>
      <div className="agent-sign-in-banner__body">{body}</div>
    </div>
  );
}
