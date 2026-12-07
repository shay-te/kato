import { useCallback, useEffect, useRef, useState } from 'react';
import { consultationRequest } from '../../api.js';
import { useBusyAction } from '../../hooks/useBusyAction.js';
import { usePolling } from '../../hooks/usePolling.js';
import { apiErrorMessage } from '../../utils/apiError.js';

export function useConsultation(taskId) {
  const [resource, setResource] = useState(null);
  const [error, setError] = useState('');
  const task = useRef(taskId);
  task.current = taskId;
  const generation = useRef(0);
  const reading = useRef(null);
  const mutation = useRef(null);
  const current = resource && resource.taskId === taskId ? resource.body : null;
  const state = current?.consultation;

  const request = useCallback(async (options) => {
    if (!options && mutation.current?.taskId === taskId) { return mutation.current.promise; }
    if (!options && reading.current?.taskId === taskId) { return reading.current.promise; }
    const version = ++generation.current;
    const promise = consultationRequest(taskId, options);
    const pending = options ? mutation : reading;
    pending.current = { taskId, promise };
    const result = await promise;
    if (pending.current?.promise === promise) { pending.current = null; }
    if (task.current !== taskId || version !== generation.current) { return result; }
    if (result.ok) { setResource({ taskId, body: result.body }); }
    const message = result.ok ? '' : apiErrorMessage(result, 'Could not reach Multi Chat Consultant.');
    setError(message);
    return result;
  }, [taskId]);

  const [busy, act] = useBusyAction(request, { scope: taskId ? `consultation:${taskId}` : '' });
  useEffect(() => {
    setError('');
    if (taskId) { request(); }
  }, [request, taskId]);
  usePolling(request, 2500, [taskId], { enabled: !!taskId && !busy && !!state?.running });

  return { state, error, busy, act, refresh: request, backends: current?.backends || [], workspaceReady: current?.workspace_ready };
}
