import { SETTINGS_TAB_REVIEW_LOOP, SETTINGS_TAB_SKILLS } from '../constants/settingsTabs.js';

// The Settings drawer's tabs, grouped for its side navigation. Twenty-odd tabs
// wrapped into four rows of pills above the panel — a wall to read before every
// change ("can you make the UI nicer?"). Grouped by what they are about, down
// the left, the panel gets the width and the operator finds a tab by its group.
//
// A tab no group names (a schema section added later) is never lost: it goes
// in "More", in the order it came.
const AGENT_TABS = [
  { backend: 'claude', id: 'schema:claude_agent', icon: 'claude' },
  { backend: 'codex', id: 'schema:codex_agent', icon: 'gpt' },
  { backend: 'grok', id: 'schema:grok_agent', icon: 'grok' },
  { backend: 'opencode', id: 'schema:opencode_agent', icon: 'opencode' },
  { backend: 'bedrock', id: 'schema:aws', icon: 'bedrock' },
  { backend: 'openhands', id: 'schema:openhands', icon: 'openhands' },
];

export const SETTINGS_NAV_GROUPS = Object.freeze([
  { label: 'Connections', ids: ['task-provider', 'git-provider', 'repositories'] },
  {
    label: 'Agents',
    ids: [...AGENT_TABS.map((tab) => tab.id), 'schema:openrouter'],
  },
  {
    label: 'How kato works',
    ids: ['automation', SETTINGS_TAB_REVIEW_LOOP, SETTINGS_TAB_SKILLS, 'prompts', 'chat', 'notifications', 'schema:email_slack', 'schema:release_notes', 'schema:general'],
  },
  {
    label: 'Safety',
    ids: ['claude-permissions', 'action-guard', 'strict-git', 'schema:sandbox', 'schema:security_scanner'],
  },
  { label: 'Infrastructure', ids: ['schema:infra'] },
]);

export const MORE_GROUP_LABEL = 'More';

const TAB_ICONS = new Map([
  ['task-provider', 'board'],
  ['git-provider', 'pull-request'],
  ['repositories', 'folder'],
  ...AGENT_TABS.map(({ id, icon }) => [id, icon]),
  ['automation', 'loop'],
  [SETTINGS_TAB_REVIEW_LOOP, 'check-double'],
  [SETTINGS_TAB_SKILLS, 'code'],
  ['prompts', 'edit'],
  ['chat', 'chat-line'],
  ['notifications', 'bell'],
  ['schema:email_slack', 'send'],
  ['schema:release_notes', 'notes'],
  ['schema:general', 'gear'],
  ['claude-permissions', 'check-double'],
  ['action-guard', 'warning'],
  ['strict-git', 'commit'],
  ['schema:sandbox', 'diff'],
  ['schema:security_scanner', 'search'],
  ['schema:infra', 'power'],
  ['schema:openrouter', 'openrouter'],
]);

export function chatAgentIcon(backend) {
  return AGENT_TABS.find((tab) => tab.backend === backend)?.icon;
}

export function settingsNavIcon(tabId) {
  return TAB_ICONS.get(tabId) || 'gear';
}

// ``tabs`` ({ id, … }) → [{ label, tabs }], each group in its own order, empty
// groups left out.
export function groupSettingsTabs(tabs) {
  const list = Array.isArray(tabs) ? tabs : [];
  const byId = new Map(list.map((tab) => [tab.id, tab]));
  const placed = new Set();
  const groups = [];
  for (const group of SETTINGS_NAV_GROUPS) {
    const members = group.ids.map((id) => byId.get(id)).filter(Boolean);
    members.forEach((tab) => placed.add(tab.id));
    if (members.length) { groups.push({ label: group.label, tabs: members }); }
  }
  const rest = list.filter((tab) => !placed.has(tab.id));
  if (rest.length) { groups.push({ label: MORE_GROUP_LABEL, tabs: rest }); }
  return groups;
}
