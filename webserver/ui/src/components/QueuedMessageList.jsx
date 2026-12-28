import { useRef } from 'react';
import Icon from './Icon.jsx';
import { withImageCountSuffix } from '../utils/pluralize.js';
import { usePublishedHeight } from '../hooks/usePublishedHeight.js';

// Edit returns a pending message to the composer. Steer delivers it immediately.
export default function QueuedMessageList({
  items,
  onSteer,
  steerDisabled = false,
  onRemove,
  onEdit,
}) {
  const listRef = useRef(null);
  const hasItems = Array.isArray(items) && items.length > 0;
  // Reserve room for this floating list at the bottom of #event-log so
  // it never covers the working indicator (the log's last entry).
  usePublishedHeight('--queued-h', listRef, hasItems);
  if (!hasItems) {
    return null;
  }
  return (
    <ul ref={listRef} className="queued-message-list" aria-label="Queued messages">
      {items.map((item) => (
        <QueuedRow
          key={item.id}
          item={item}
          onSteer={onSteer}
          steerDisabled={steerDisabled}
          onRemove={onRemove}
          onEdit={onEdit}
        />
      ))}
    </ul>
  );
}

function QueuedRow({ item, onSteer, steerDisabled, onRemove, onEdit }) {
  const text = String(item?.text || '').trim();
  const imageCount = Array.isArray(item?.images) ? item.images.length : 0;
  const display = withImageCountSuffix(text, imageCount, { separator: ' · ', label: '' });
  const steerTooltip = steerDisabled
    ? 'Steer is paused while the agent is stopping.'
    : 'Steer — deliver this message now, even while the agent is working.';

  return (
    <li className="queued-message-row">
      <span className="queued-message-glyph" aria-hidden="true">
        <Icon name="history" />
      </span>
      <span
        className="queued-message-text"
        data-tooltip={text}
      >
        {display || '(empty draft)'}
      </span>
      <button
        type="button"
        className="queued-message-edit tooltip-above"
        data-tooltip="Move this message back to the main text box. Send it again when you’re ready."
        aria-label="Edit queued message"
        onClick={() => onEdit(item.id)}
      >
        <Icon name="edit" />
      </button>
      <button
        type="button"
        className="queued-message-steer tooltip-above"
        data-tooltip={steerTooltip}
        aria-label="Steer (deliver now)"
        onClick={() => onSteer && onSteer(item.id)}
        disabled={steerDisabled}
      >
        <Icon name="arrow-up" />
        <span className="queued-message-steer-label">Steer</span>
      </button>
      <button
        type="button"
        className="queued-message-remove tooltip-above"
        data-tooltip="Remove this queued message — it will not be sent."
        aria-label="Remove queued message"
        onClick={() => onRemove && onRemove(item.id)}
      >
        <Icon name="xmark" />
      </button>
    </li>
  );
}
