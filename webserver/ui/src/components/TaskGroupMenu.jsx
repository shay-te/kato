import { useEffect, useState } from 'react';
import { useClampedPointMenu } from '../hooks/useClampedPointMenu.js';
import { useEscapeKey } from '../hooks/useEscapeKey.js';
import { groupNameError, UNGROUPED } from '../utils/taskGroups.js';
import AnchoredMenu from './AnchoredMenu.jsx';
import { DependencyEditor } from './TaskDependencies.jsx';
import Icon from './Icon.jsx';

function Item({ children, icon, action, reason, hint, current }) {
  const tooltip = reason || hint;
  const disabled = Boolean(reason);
  const mark = current && <Icon name="check" />;
  return (
    <button type="button" role="menuitem" className="anchored-menu-item" onClick={action}
      disabled={disabled} data-tooltip={tooltip}>
      <Icon name={icon} /><span className="anchored-menu-name">{children}</span>{mark}
    </button>
  );
}

function GroupNameForm({ model }) {
  const { groups, menu, update } = model;
  const rename = menu.view === 'rename';
  const current = rename ? menu.name : '';
  const [label, setLabel] = useState(current);
  const error = groupNameError(groups, label, current);
  const disabled = Boolean(error);
  const message = label && error && <small role="alert">{error}</small>;
  const title = rename ? 'Rename group' : 'New group';
  const submit = rename ? 'Save' : 'Create';
  function save(event) {
    event.preventDefault();
    if (!error) { update({ ...menu, type: menu.view, label }); }
  }
  return (
    <form className="task-group-form" onSubmit={save}>
      <label>{title}
        <input aria-label="Group name" autoFocus value={label} placeholder="Group name"
          onFocus={(event) => event.target.select()} onChange={(event) => setLabel(event.target.value)} />
      </label>
      {message}
      <button type="submit" disabled={disabled} data-tooltip={error}>{submit}</button>
    </form>
  );
}

export default function TaskGroupMenu({ model, sessions, refresh }) {
  const { groups, menu, setMenu, update, move } = model;
  const { name, id, view } = menu;
  const close = () => { setMenu(null); };
  const { menuRef, style } = useClampedPointMenu(menu);
  useEscapeKey(close);
  useEffect(() => {
    menuRef.current?.querySelector('button[role="menuitem"]:enabled')?.focus();
  }, [view, menuRef]);
  function show(next) {
    setMenu({ ...menu, view: next });
  }
  function run(type, fields) {
    update({ type, name, ...fields });
  }
  const create = <Item icon="folder-plus" action={() => show('create')}>New group…</Item>;
  let content;
  if (view === 'task') {
    content = (
      <>
        <Item icon="chevron-right" action={() => show('move')}>Move to</Item>
        <Item icon="subtask" action={() => show('dependencies')}>Depends on…</Item>
      </>
    );
  } else if (view === 'dependencies') {
    content = <DependencyEditor taskId={menu.taskId} sessions={sessions} close={close} refresh={refresh} />;
  } else if (view === 'move') {
    const choices = groups.map((group) => {
      const current = group.name === name;
      const reason = current ? 'This task is already in this group.' : '';
      return (
        <Item key={group.name} icon="folder" action={() => move(id, group.name)}
          current={current} reason={reason} hint={group.name}>{group.name}</Item>
      );
    });
    content = <><div className="task-group-caption">Move {id} to</div>{choices}{create}</>;
  } else if (view === 'manage') {
    const first = groups[1].name === name;
    const last = groups.at(-1).name === name;
    const up = first ? 'This is the first custom group. Ungrouped always stays above it.' : '';
    const down = last ? 'This is the last custom group.' : '';
    const custom = name !== UNGROUPED && (
      <>
        <Item icon="edit" action={() => show('rename')}>Rename group</Item>
        <Item icon="arrow-up" reason={up} action={() => run('reorder', { direction: -1 })}>Move up</Item>
        <Item icon="arrow-down" reason={down} action={() => run('reorder', { direction: 1 })}>Move down</Item>
        <Item icon="trash" hint="Remove the group and keep its tasks in Ungrouped."
          action={() => run('delete')}>Delete group</Item>
      </>
    );
    content = (
      <>
        {custom}
        <Item icon="chevron-right" action={() => update({ type: 'fold', collapsed: true })}>Collapse all</Item>
        <Item icon="chevron-down" action={() => update({ type: 'fold', collapsed: false })}>Expand all</Item>
        {create}
      </>
    );
  } else {
    content = <GroupNameForm model={model} />;
  }
  const popup = { open: true, close, menuRef, style };
  return (
    <AnchoredMenu menu={popup} label="Task groups" className="task-group-menu" backdropClassName="task-group-backdrop">
      {content}
    </AnchoredMenu>
  );
}
