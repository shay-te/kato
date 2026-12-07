import { chatAgentIcon } from '../../utils/settingsNavGroups.js';
import { backendLabel } from '../AgentBackendChip.jsx';

const AGENT_FIELDS = new Set(['KATO_AGENT_BACKEND', 'KATO_CHAT_AGENT']);

const LOG_OPTIONS = {
  debug: { label: 'Debug', icon: 'code', tone: 'muted' },
  info: { label: 'Info', icon: 'notes', tone: 'info' },
  warning: { label: 'Warning', icon: 'warning', tone: 'warning' },
  error: { label: 'Error', icon: 'xmark', tone: 'error' },
  critical: { label: 'Critical', icon: 'bell', tone: 'error' },
};

const EFFORT_OPTIONS = {
  '': { label: 'Model default', icon: 'gear' },
  none: { label: 'None', icon: 'minus', tone: 'muted' },
  minimal: { label: 'Minimal', icon: 'dot', tone: 'muted' },
  low: { label: 'Low', icon: 'arrow-down', tone: 'muted' },
  medium: { label: 'Medium', icon: 'chart', tone: 'info' },
  high: { label: 'High', icon: 'arrow-up', tone: 'emphasis' },
  xhigh: { label: 'Extra high', icon: 'chevron-up', tone: 'emphasis' },
  max: { label: 'Maximum', icon: 'power', tone: 'emphasis' },
};

const FIELD_OPTIONS = new Map([
  ['KATO_LOG_LEVEL', LOG_OPTIONS],
  ['KATO_WORKFLOW_LOG_LEVEL', LOG_OPTIONS],
  ['OPENHANDS_LOG_LEVEL', LOG_OPTIONS],
  ['KATO_CLAUDE_EFFORT', EFFORT_OPTIONS],
  ['KATO_CODEX_EFFORT', EFFORT_OPTIONS],
  ['KATO_GROK_EFFORT', EFFORT_OPTIONS],
  ['KATO_OPENCODE_EFFORT', EFFORT_OPTIONS],
  ['OPENHANDS_PULL_POLICY', {
    missing: { label: 'When missing', icon: 'box', tone: 'info' },
    always: { label: 'Always', icon: 'refresh', tone: 'info' },
    never: { label: 'Never', icon: 'stop', tone: 'muted' },
  }],
  ['KATO_RELEASE_NOTES_DESTINATION', {
    file: { label: 'Local file', icon: 'file' },
    file_and_google_doc: { label: 'Local file and Google Docs', icon: 'external-link', tone: 'info' },
  }],
]);

export function schemaSelectOptions(field) {
  const agent = AGENT_FIELDS.has(field.key);
  const presentation = FIELD_OPTIONS.get(field.key) || {};
  return (field.options || []).map((value) => {
    const option = agent
      ? { label: backendLabel(value), icon: chatAgentIcon(value) }
      : Object.hasOwn(presentation, value) ? presentation[value] : {};
    return {
      value,
      label: field.option_labels?.[value] || option.label || (value === '' ? '(default)' : value),
      icon: option.icon,
      tone: option.tone,
    };
  });
}
