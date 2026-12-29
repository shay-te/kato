export function navigateMenu(event) {
  if (!event.target.matches('[role^="menuitem"]')) { return; }
  if (event.key === 'Tab') { event.stopPropagation(); }
  if (!['ArrowUp', 'ArrowDown', 'Home', 'End'].includes(event.key)) { return; }
  event.preventDefault();
  const items = Array.from(event.currentTarget.querySelectorAll('[role^="menuitem"]:enabled'));
  const index = items.indexOf(event.target);
  let next = 0;
  if (event.key === 'End') { next = items.length - 1; }
  if (event.key === 'ArrowUp') { next = (index - 1 + items.length) % items.length; }
  if (event.key === 'ArrowDown') { next = (index + 1) % items.length; }
  items[next]?.focus();
}
