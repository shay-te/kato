import { useEffect, useRef } from 'react';
import { revealInView } from '../utils/scrollUtils.js';

// The composer's autocomplete dropdown: files after ``@``, commands and skills
// after ``/``. Pure presentational: MessageForm owns the textarea, the filtered
// ``items``, the ``activeIndex`` and all keyboard handling; ``rowOf(item)`` says
// what a row shows ({key, name, detail, tag}).
//
// Rows use onMouseDown (not onClick) + preventDefault so a pick does NOT
// blur the textarea first — mousedown fires before blur, so focus/caret stay put
// and MessageForm can insert the reference and restore the caret.
export default function ComposerMentionMenu({
  items, activeIndex, onSelect, onHover, rowOf, label, emptyText,
}) {
  const listRef = useRef(null);

  // Keep the highlighted row visible as the operator arrows through a long list.
  useEffect(() => {
    revealInView(listRef.current?.children?.[activeIndex]);
  }, [activeIndex]);

  return (
    <div className="composer-mention-menu" role="listbox" aria-label={label}>
      {items.length === 0 ? (
        <div className="composer-mention-empty">{emptyText}</div>
      ) : (
        <ul ref={listRef} className="composer-mention-list">
          {items.map((item, index) => {
            const { key, name, detail, tag } = rowOf(item);
            return (
              <li
                key={key}
                role="option"
                aria-selected={index === activeIndex}
                className={`composer-mention-item${index === activeIndex ? ' is-active' : ''}`}
                onMouseDown={(event) => { event.preventDefault(); onSelect(item); }}
                onMouseEnter={() => onHover && onHover(index)}
              >
                <span className="composer-mention-name">{name}</span>
                <span className="composer-mention-path">{detail}</span>
                {tag && <span className="composer-mention-repo">{tag}</span>}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
