import { useLayoutEffect, useRef, useState } from 'react';
import { fetchBackgroundOutput, fetchToolOutput } from '../api.js';
import { usePickerData } from '../hooks/usePickerData.js';
import { usePolling } from '../hooks/usePolling.js';
import { isPinnedToBottom, scrollToBottom } from '../utils/scrollUtils.js';
import { humanSize } from '../utils/textAttachment.js';
import { cx } from '../utils/cx.js';
import { displayLog } from './chatActivity.js';

export default function CommandOutput({ taskId, activity, job = activity?.job }) {
  const [expanded, setExpanded] = useState(!activity);
  const [live, setLive] = useState(null);
  const [error, setError] = useState('');
  const polling = Boolean(expanded && job);
  usePolling(async () => {
    try {
      const result = await fetchBackgroundOutput(taskId, job);
      setLive(result);
      setError('');
    } catch (err) {
      setError(err.message || 'Cannot read output. Retrying…');
    }
  }, 3000, [taskId, job?.taskId], { enabled: polling });
  const summary = activity ? `Output · ${activity.status}` : 'Output';
  const classes = cx('command-output', activity?.running && 'running', activity?.failed && 'failed');
  const log = job || activity?.finishedJob ? live || activity?.log : activity?.log;
  const saved = activity?.toolId && !log;
  const warning = job && error && <div role="status">{error}</div>;
  const placeholder = job && !log ? 'Loading output…' : 'Waiting for output…';
  const visible = !warning || log;
  const body = expanded && (saved
    ? <SavedOutput taskId={taskId} toolId={activity.toolId} />
    : visible && <LogText log={log} placeholder={placeholder} />);
  return (
    <details className={classes} open={expanded} onToggle={(event) => { setExpanded(event.currentTarget.open); }}>
      <summary>{summary}</summary>
      {warning}
      {body}
    </details>
  );
}

function SavedOutput({ taskId, toolId }) {
  const { data, error } = usePickerData(() => fetchToolOutput(taskId, toolId), [taskId, toolId]);
  if (error) { return <div role="status">{error} Reopen output to retry.</div>; }
  return <LogText log={data} placeholder="Loading output…" />;
}

function LogText({ log: raw, placeholder }) {
  const log = displayLog(raw);
  const output = useRef(null);
  const pinned = useRef(true);
  useLayoutEffect(() => {
    if (pinned.current) { scrollToBottom(output.current); }
  }, [log?.output]);
  function onScroll() {
    pinned.current = isPinnedToBottom(output.current);
  }
  const text = log ? log.output || 'No output.' : placeholder;
  const tail = log?.truncated && <small>Showing the end of {humanSize(log.total_bytes)} of output.</small>;
  return (
    <>
      <pre ref={output} onScroll={onScroll}>{text}</pre>
      {tail}
    </>
  );
}
