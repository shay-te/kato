import { useCallback } from 'react';
import {
  fetchEffortLevels, fetchModels, fetchSessionEffort, fetchSessionModel, setSessionEffort, setSessionModel,
} from '../api.js';
import { useSessionOption } from './useSessionOption.js';

// A chat's model and effort pickers, as the composer's props. For the agent the
// chat runs on: each has its own models and effort levels, and the chat's pick
// is kept per agent on the server.
export function useModelAndEffort(chatId, backend) {
  const fetchAgentModels = useCallback((force) => fetchModels(force, backend), [backend]);
  const fetchAgentEffortLevels = useCallback((force) => fetchEffortLevels(force, backend), [backend]);
  const [availableModels, selectedModel, onModelChange] = useSessionOption(chatId, {
    fetchOptions: fetchAgentModels,
    optionsKey: 'models',
    catalogKey: `models:${backend}`,
    fetchCurrent: fetchSessionModel,
    currentKey: 'model',
    setCurrent: setSessionModel,
  });
  const [effortLevels, selectedEffort, onEffortChange, effortDefault] = useSessionOption(chatId, {
    fetchOptions: fetchAgentEffortLevels,
    optionsKey: 'levels',
    catalogKey: `levels:${backend}`,
    fetchCurrent: fetchSessionEffort,
    currentKey: 'effort',
    setCurrent: setSessionEffort,
    // ``/api/effort-levels`` carries the concrete default kato falls back
    // to (no more "Auto"); the picker shows it when the chat has no override.
    defaultKey: 'default',
  });
  return {
    availableModels, selectedModel, onModelChange, effortLevels, selectedEffort, effortDefault, onEffortChange,
  };
}
