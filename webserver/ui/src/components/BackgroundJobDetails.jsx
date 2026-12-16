import { useState } from 'react';
import { stopBackgroundJob } from '../api.js';
import { useBusyAction } from '../hooks/useBusyAction.js';
import CommandOutput from './CommandOutput.jsx';
import { apiErrorMessage } from '../utils/apiError.js';
import { hasJobOutput, jobStatus, stopReason } from './agentMapHelpers.js';

export default function BackgroundJobDetails({ taskId, job, now }) {
  const [stopError, setStopError] = useState('');
  const [requestedAt, setRequestedAt] = useState(0);
  const waiting = requestedAt > now - 8;
  const [busy, stop] = useBusyAction(async () => {
    setRequestedAt(0);
    setStopError('');
    const result = await stopBackgroundJob(taskId, job);
    if (result.ok) { setRequestedAt(Date.now() / 1000); }
    else { setStopError(apiErrorMessage(result, 'Could not stop this task.')); }
    return result;
  });
  const reason = stopReason(job, busy, waiting);
  const tooltip = reason || 'Stop only this background task. The chat stays open.';
  const disabled = Boolean(reason);
  const stopping = busy || waiting;
  const buttonText = stopping ? 'Stopping…' : 'Stop';
  const unconfirmed = requestedAt > 0 && !waiting;
  const message = unconfirmed ? 'The agent has not confirmed the stop. You can try again.' : stopError;
  const error = message && <div role="alert">{message}</div>;
  const progress = job.progress && <div>{job.progress}</div>;
  const output = hasJobOutput(job) && <CommandOutput taskId={taskId} job={job} />;
  const status = jobStatus(job, now, stopping);
  return (
    <>
      <span>{status}</span>
      {progress}
      {output}
      {error}
      <button type="button" className="agent-map-stop" data-tooltip={tooltip}
        disabled={disabled} onClick={stop}>
        {buttonText}
      </button>
    </>
  );
}
