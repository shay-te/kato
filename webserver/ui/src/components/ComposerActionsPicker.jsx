import { useLayoutEffect, useRef, useState } from 'react';
import { useDismissOnOutsidePointerOrEscape } from '../hooks/useDismissOnOutsidePointerOrEscape.js';
import { cx } from '../utils/cx.js';
import { revealInView } from '../utils/scrollUtils.js';

const STEP_BY_KEY = { ArrowDown: 1, ArrowUp: -1 };

/**
 * One setting of the actions menu: its value, and the list to change it.
 *
 * Drawn by the page, not a native <select>: the computer draws that one's list,
 * and a click outside only closes the list — the page never hears of it, so
 * closing the menu took a second click. Here one click outside closes both.
 */
export default function ComposerActionsPicker({ label, value, options, disabled = false, onChange }) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef(null);
  const buttonRef = useRef(null);
  const listRef = useRef(null);
  const current = options.find((option) => option.id === value);

  useDismissOnOutsidePointerOrEscape(open, () => setOpen(false), rootRef);
  useLayoutEffect(() => {
    if (!open) { return; }
    revealInView(listRef.current);
    listRef.current.querySelector('[aria-selected="true"]')?.focus({ preventScroll: true });
  }, [open]);

  function pick(id) {
    setOpen(false);
    if (id !== value && typeof onChange === 'function') { onChange(id); }
  }

  function onKeyDown(event) {
    if (!open) { return; }
    if (event.key === 'Escape') {
      // Only the list: the menu around it closes on the next Escape.
      event.stopPropagation();
      setOpen(false);
      buttonRef.current.focus();
      return;
    }
    const step = STEP_BY_KEY[event.key];
    if (!step) { return; }
    event.preventDefault();
    const rows = [...listRef.current.children];
    const next = rows.indexOf(document.activeElement) + step;
    rows[Math.min(Math.max(next, 0), rows.length - 1)].focus();
  }

  return (
    <div className="composer-actions-picker" ref={rootRef} onKeyDown={onKeyDown}>
      <button
        type="button"
        role="combobox"
        ref={buttonRef}
        className="composer-actions-select"
        aria-label={label}
        aria-haspopup="listbox"
        aria-expanded={open}
        disabled={disabled}
        onClick={() => setOpen((was) => !was)}
      >
        <span>{current ? current.label : value}</span>
        <span className="composer-actions-select-arrow" aria-hidden="true">▾</span>
      </button>
      {open && (
        <div className="composer-actions-options" role="listbox" aria-label={label} ref={listRef}>
          {options.map((option) => (
            <button
              key={option.id}
              type="button"
              role="option"
              aria-selected={option.id === value}
              className={cx('composer-actions-option', option.id === value && 'is-active')}
              onClick={() => pick(option.id)}
            >
              {option.label}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
