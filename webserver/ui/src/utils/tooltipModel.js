function shortHeading(text) {
  return text && text.length <= 48 && !text.includes('\n') ? text : '';
}

// Only recognise shortcuts in action text. A file name or comment can contain the same characters.
const SHORTCUT = / \((?:or press )?((?:(?:Cmd|Ctrl|Shift|⌘\/Ctrl)\+)+(?:Enter|[A-Z])(?: or Ctrl\+Enter)?|Enter|Esc(?:ape)?)\)/;

export function tooltipModel(node, text) {
  const { tipTitle, tipLabel, tipValue } = node.dataset;
  const rows = tipLabel && tipValue ? [{ label: tipLabel, value: tipValue, tone: 'highlight' }] : [];
  const action = node.matches('button, a');
  const shortcut = action && text.match(SHORTCUT);
  const words = shortcut ? text.replace(SHORTCUT, '') : text;
  const label = shortHeading(node.getAttribute('aria-label')?.trim());
  const split = words.indexOf(' — ');
  const prefix = split > 0 && action ? shortHeading(words.slice(0, split)) : '';
  const buttonText = action && shortHeading(node.textContent.trim());
  const title = tipTitle || label || prefix || buttonText || shortHeading(words) || '';
  const repeatsTitle = words === title || words === title + '.';
  const description = repeatsTitle ? '' : words;
  const disabled = node.matches(':disabled, [aria-disabled="true"]');
  const agentBadge = disabled ? { kind: 'wait', label: 'Unavailable' } : null;
  const icon = action && node.querySelector(':scope > svg[data-icon]')?.dataset.icon;
  return {
    title, icon, agentBadge, rows, shortcut: shortcut?.[1],
    description: prefix && title === prefix ? words.slice(split + 3) : description,
  };
}

export function tooltipPlacement(node) {
  const plan = node.closest('.plan-proposal-actions');
  const above = plan || node.matches('.tooltip-above');
  const left = node.matches('.tooltip-start, .tooltip-anchor-left, .plan-proposal-discard');
  const right = plan || node.matches('.tooltip-end, .tooltip-anchor-right, .session-header-actions *');
  const align = left ? 'start' : right ? 'end' : 'center';
  return { placement: above ? 'above' : 'below', align };
}
