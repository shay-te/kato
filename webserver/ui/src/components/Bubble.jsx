import { BUBBLE_KIND } from '../constants/bubbleKind.js';
import { useAgentName } from '../contexts/AgentNameContext.jsx';
import MarkdownContent from './MarkdownContent.jsx';

const KIND_LABELS = {
  [BUBBLE_KIND.USER]: 'You',
  // ASSISTANT is deliberately absent: it is the AGENT'S NAME, which depends
  // on the tab, and a constant here labelled Codex's replies "CLAUDE".
  [BUBBLE_KIND.TOOL]: 'Tool',
  [BUBBLE_KIND.SYSTEM]: 'System',
  [BUBBLE_KIND.ERROR]: 'Error',
};

// ``agentName`` names the assistant. Defaulted rather than required so the
// non-chat surfaces that render bubbles keep working; every chat bubble is
// given the real name by EventLog.
// ``tone`` is an optional modifier class for bubbles that share a KIND but
// record opposite outcomes — an approval and a denial are both `system`, and
// rendered identically they were indistinguishable at a glance in a long
// feed ("he shows the same color if I approve or deny").
export default function Bubble({ kind, children, agentName = '', tone = '', markdown = false }) {
  const contextName = useAgentName();
  const label = kind === BUBBLE_KIND.ASSISTANT
    ? (agentName || contextName)
    : (KIND_LABELS[kind] || kind);
  const className = tone ? `bubble ${kind} ${tone}` : `bubble ${kind}`;
  const content = markdown ? <MarkdownContent chat>{children}</MarkdownContent> : children;
  return (
    <div className={className}>
      <span className="bubble-dot" aria-hidden="true" />
      <div className="bubble-body">
        <div className="bubble-label">{label}</div>
        <div className="bubble-content">{content}</div>
      </div>
    </div>
  );
}
