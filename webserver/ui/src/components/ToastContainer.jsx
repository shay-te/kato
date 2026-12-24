import { useEffect, useState } from 'react';
import { toastStore } from '../stores/toastStore.js';
import { toastGlyph } from './toastReport.js';

// Renders the active toasts as a stack at top-center of the page.
// Mount this once at App level; it subscribes to the toast store on
// mount and re-renders when toasts are pushed or dismissed.
export default function ToastContainer() {
  const [toasts, setToasts] = useState([]);
  useEffect(() => toastStore.subscribe(setToasts), []);
  if (toasts.length === 0) { return null; }
  const cards = toasts.map((entry) => (
    <ToastCard key={entry.id} entry={entry} onDismiss={() => toastStore.dismiss(entry.id)} />
  ));
  return <div className="toast-container" role="status" aria-live="polite">{cards}</div>;
}

function ToastMessage({ message, repoRows }) {
  // Dragging a report scrollbar must not dismiss the card.
  function handleClick(event) {
    const el = event.currentTarget;
    if (el.scrollHeight > el.clientHeight) { event.stopPropagation(); }
  }

  if (!repoRows) {
    return <pre className="toast-message" onClick={handleClick}>{message}</pre>;
  }
  const rows = repoRows.map((row, index) => {
    if (typeof row === 'string') {
      return <li key={index}>{row}</li>;
    }
    const marker = toastGlyph(row.kind);
    return (
      <li className="toast-repo" data-kind={row.kind} key={index}>
        <span className="toast-marker">{marker}</span>
        <strong>{row.repository}</strong>
        <span className="toast-detail">{row.detail}</span>
      </li>
    );
  });
  return <ul className="toast-message toast-report" role="list" onClick={handleClick}>{rows}</ul>;
}

function ToastCard({ entry, onDismiss }) {
  const className = `toast toast-${entry.kind || 'info'}`;
  const taskId = String(entry.taskId || '').trim();
  const taskSummary = String(entry.taskSummary || '').trim();
  const taskLabel = taskSummary ? `${taskId} — ${taskSummary}` : taskId;
  const summary = taskSummary && <span className="toast-task-summary">{taskSummary}</span>;
  const task = taskId && (
    <div className="toast-task" data-tooltip={taskLabel}>
      <span className="toast-task-id">{taskId}</span>
      {summary}
    </div>
  );
  const glyph = toastGlyph(entry.kind);
  const title = entry.title && <strong className="toast-title">{entry.title}</strong>;
  const message = entry.message && <ToastMessage message={entry.message} repoRows={entry.repoRows} />;
  const sticky = entry.durationMs === 0;
  const dismissOnClick = sticky ? undefined : onDismiss;
  function handleKeyDown(event) {
    if (event.key === 'Escape' || (!sticky && event.key === 'Enter')) { onDismiss(); }
  }

  return (
    <div className={className} onClick={dismissOnClick} role="alert" tabIndex={0} onKeyDown={handleKeyDown}>
      <span className="toast-glyph" aria-hidden="true">{glyph}</span>
      <div className="toast-body">
        {task}
        {title}
        {message}
      </div>
      <button
        type="button"
        className="toast-close"
        aria-label="Dismiss notification"
        data-tooltip="Dismiss notification"
        onClick={(e) => { e.stopPropagation(); onDismiss(); }}
      >
        ×
      </button>
    </div>
  );
}
