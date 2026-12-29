import { useState } from 'react';
import { cx } from '../utils/cx.js';
import Icon from './Icon.jsx';

export default function TaskGroupHeader({ section, model, dragged, endDrag }) {
  const [over, setOver] = useState(false);
  const { name, count, collapsed, active, waiting } = section;
  const icon = collapsed ? 'chevron-right' : 'chevron-down';
  const toggle = collapsed ? 'Expand' : 'Collapse';
  const label = `${toggle} ${name}`;
  const manage = `Manage ${name}`;
  const expanded = !collapsed;
  const attentionLabel = `${waiting} awaiting attention`;
  const badge = waiting > 0 && (
    <span className="task-group-wait" aria-label={attentionLabel} data-tooltip={attentionLabel}>
      <Icon name="bell" />{waiting}
    </span>
  );
  const classes = cx('task-group', over && 'drop-target', active && collapsed && 'has-active');
  function options(event) {
    event.preventDefault();
    model.open(event, 'manage', name);
  }
  function dragOver(event) {
    if (!dragged) { return; }
    event.preventDefault();
    setOver(true);
  }
  function drop(event) {
    if (!dragged) { return; }
    event.preventDefault();
    setOver(false);
    model.move(dragged, name);
    endDrag();
  }
  return (
    <li className={classes} onContextMenu={options} onDragOver={dragOver}
      onDragLeave={() => setOver(false)} onDrop={drop}>
      <button type="button" className="task-group-toggle" aria-label={label} aria-expanded={expanded}
        data-tooltip={label} onClick={() => model.update({ type: 'fold', name, collapsed: expanded })}>
        <Icon name={icon} /><span className="anchored-menu-name">{name}</span>{badge}<span>{count}</span>
      </button>
      <button type="button" className="task-group-options" aria-label={manage}
        data-tooltip="Manage group, collapse all or expand all" onClick={options}>•••</button>
    </li>
  );
}
