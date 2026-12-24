import { useEffect, useId, useRef } from 'react';
import AnchoredMenu from '../AnchoredMenu.jsx';
import Icon from '../Icon.jsx';
import { useAnchoredMenu } from '../../hooks/useAnchoredMenu.js';
import { cx } from '../../utils/cx.js';
import SettingsIcon from './SettingsIcon.jsx';

const ENABLED_ITEM = '[role="menuitemradio"]:enabled';

export default function SettingsChoice({
  label, options, value, onChange, triggerClassName = 'settings-drawer-input', disabled, busy, tooltip,
}) {
  const menu = useAnchoredMenu();
  const triggerRef = useRef(null);
  const valueId = useId();
  const selected = options.find((option) => option.value === value);
  const selectedLabel = selected?.label || label;
  const selectedIcon = selected?.icon ? <SettingsIcon name={selected.icon} /> : null;
  const { menuRef, open } = menu;
  const triggerClass = cx(triggerClassName, 'settings-choice');
  const unavailable = disabled || !options.length;
  const hint = open ? undefined : tooltip;
  const helpId = `${valueId}-help`;
  const describedBy = tooltip ? `${valueId} ${helpId}` : valueId;
  const help = tooltip && <span hidden id={helpId}>{tooltip}</span>;

  useEffect(() => {
    if (!open) { return; }
    const item = menuRef.current?.querySelector(`${ENABLED_ITEM}[aria-checked="true"]`)
      || menuRef.current?.querySelector(ENABLED_ITEM);
    item?.focus();
  }, [menuRef, open]);

  function closeAndFocus() {
    menu.close();
    triggerRef.current?.focus();
  }

  function onOptionKeyDown(event) {
    if (event.key === 'Escape' || event.key === 'Tab') {
      if (event.key === 'Escape') { event.stopPropagation(); }
      closeAndFocus();
      return;
    }
    if (!['ArrowUp', 'ArrowDown', 'Home', 'End'].includes(event.key)) { return; }
    event.preventDefault();
    const items = Array.from(menuRef.current?.querySelectorAll(ENABLED_ITEM) || []);
    const index = items.indexOf(event.currentTarget);
    let next = 0;
    if (event.key === 'End') { next = items.length - 1; }
    if (event.key === 'ArrowUp') { next = (index - 1 + items.length) % items.length; }
    if (event.key === 'ArrowDown') { next = (index + 1) % items.length; }
    items[next]?.focus();
  }

  const choices = options.map((option) => {
    const active = option.value === value;
    const icon = option.icon ? <SettingsIcon name={option.icon} /> : null;
    const check = active ? <Icon name="check" className="settings-choice-check" /> : null;
    return (
      <button
        key={option.value}
        type="button"
        role="menuitemradio"
        aria-checked={active}
        disabled={option.disabled}
        data-tip-title={option.label}
        data-tooltip={option.description}
        tabIndex={-1}
        className="anchored-menu-item"
        data-tone={option.tone}
        onKeyDown={onOptionKeyDown}
        onClick={() => {
          closeAndFocus();
          onChange(option.value);
        }}
      >
        {icon}
        <span className="anchored-menu-name">{option.label}</span>
        {check}
      </button>
    );
  });

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        className={triggerClass}
        data-tone={selected?.tone}
        data-tooltip={hint}
        aria-label={label}
        aria-describedby={describedBy}
        aria-busy={busy}
        aria-haspopup="menu"
        aria-expanded={open}
        disabled={unavailable}
        onClick={menu.toggle}
        onKeyDown={(event) => {
          if (!open && ['ArrowDown', 'ArrowUp'].includes(event.key)) {
            event.preventDefault();
            menu.toggle(event);
          }
        }}
      >
        {selectedIcon}
        <span id={valueId} className="anchored-menu-name">{selectedLabel}</span>
        <Icon name="chevron-down" className="settings-choice-check" />
      </button>
      {help}
      <AnchoredMenu
        menu={menu}
        label={label}
        className="settings-choice-menu"
        backdropClassName="settings-choice-backdrop"
      >
        {choices}
      </AnchoredMenu>
    </>
  );
}
