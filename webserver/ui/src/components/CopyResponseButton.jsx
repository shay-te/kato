import { useCopyAction } from '../hooks/useCopyAction.js';
import Icon from './Icon.jsx';

export default function CopyResponseButton({ getText, label = 'response' }) {
  const { copied, copy } = useCopyAction();
  const accessibleLabel = `Copy ${label}`;
  const tooltip = copied ? 'Copied' : `Copy the full ${label}`;
  const icon = copied ? 'check' : 'copy';
  const text = copied ? 'Copied' : 'Copy';
  return (
    <button type="button" className="chat-turn-copy tooltip-start"
      onClick={(event) => copy(getText(event), event)} aria-label={accessibleLabel} data-tooltip={tooltip}>
      <Icon name={icon} />
      <span className="chat-turn-copy-label">{text}</span>
    </button>
  );
}
