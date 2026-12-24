import { useId, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { placeHoverCard } from '../utils/hoverCardPlacement.js';
import Icon from './Icon.jsx';
import { cx } from '../utils/cx.js';

// All cards live outside scrolling panels, including settings and modal dialogs.
export default function TabTooltip({ anchor, model, placement = 'beside', align = 'start' }) {
  const id = useId();
  const cardRef = useRef(null);
  const [pos, setPos] = useState(null);
  const node = anchor.node;

  useLayoutEffect(() => {
    const previous = node.getAttribute('aria-describedby');
    const description = cx(previous, id);
    node.setAttribute('aria-describedby', description);
    return () => {
      if (node.getAttribute('aria-describedby') !== description) { return; }
      if (previous) { node.setAttribute('aria-describedby', previous); }
      else { node.removeAttribute('aria-describedby'); }
    };
  }, [id, node]);

  useLayoutEffect(() => {
    const viewport = { width: window.innerWidth, height: window.innerHeight };
    const rect = node.getBoundingClientRect();
    const card = cardRef.current;
    const size = { width: card.offsetWidth, height: card.scrollHeight + card.offsetHeight - card.clientHeight };
    setPos(placeHoverCard(rect, size, viewport, placement, align));
  }, [node, model, placement, align]);

  const compact = !(model.summary || model.description || model.rows.length || model.caption);
  const className = cx(
    'tab-tooltip', pos ? `is-${pos.placement}` : 'is-measuring',
    pos?.maxHeight && 'is-scrollable', compact && 'is-compact',
  );
  const style = pos && { top: pos.top, left: pos.left, maxHeight: pos.maxHeight };
  const caption = model.caption && <p className="tab-tooltip-caption">{model.caption}</p>;
  const dotClass = `tab-tooltip-dot status-${model.statusKey}`;
  const dot = model.statusKey && <span className={dotClass} />;
  const icon = model.icon && <Icon name={model.icon} className="tab-tooltip-icon" />;
  const title = model.title || model.taskId;
  const name = title && <strong className="tab-tooltip-id">{title}</strong>;
  const shortcut = model.shortcut && <kbd>{model.shortcut}</kbd>;
  const badgeClass = `tab-tooltip-badge is-${model.agentBadge?.kind}`;
  const badge = model.agentBadge && <span className={badgeClass}>{model.agentBadge.label}</span>;
  const showHeader = title || badge || shortcut;
  const heading = showHeader && (
    <header className="tab-tooltip-head">
      {dot}
      {icon}
      {name}
      {shortcut}
      {badge}
    </header>
  );
  const summary = model.summary && <p className="tab-tooltip-summary">{model.summary}</p>;
  const description = model.description && <p className="tab-tooltip-description">{model.description}</p>;
  const rows = model.rows.map((row) => {
    const tone = row.tone ? `tone-${row.tone}` : '';
    return (
      <div className="tab-tooltip-row" key={row.label}>
        <dt>{row.label}</dt>
        <dd className={tone}>{row.value}</dd>
      </div>
    );
  });
  const facts = rows.length > 0 && <dl className="tab-tooltip-rows">{rows}</dl>;
  const card = (
    <div id={id} ref={cardRef} className={className} style={style} role="tooltip" onClick={(event) => event.stopPropagation()}>
      {caption}
      {heading}
      {summary}
      {description}
      {facts}
    </div>
  );
  return createPortal(card, document.body);
}
