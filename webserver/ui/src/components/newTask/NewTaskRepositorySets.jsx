import { useState } from 'react';
import { cx } from '../../utils/cx.js';
import Icon from '../Icon.jsx';
import {
  deleteRepositorySet, saveRepositorySet, toggleRepositorySet, useRepositorySets,
} from './repositorySetStore.js';

// One click picks a whole group of repositories: a named set, or one of the
// last selections. ``known`` leaves out repositories kato no longer has.
export default function NewTaskRepositorySets({ selected, known, onChange }) {
  const { sets, recent } = useRepositorySets();
  const [name, setName] = useState('');
  const present = (repositories) => repositories.filter((id) => known.includes(id));
  function save() {
    saveRepositorySet(name.trim(), selected);
    setName('');
  }
  const setChips = sets.map((set) => {
    const repositories = present(set.repositories);
    const on = repositories.length > 0 && repositories.every((id) => selected.includes(id));
    return (
      <span key={set.name} className={cx('new-task-set', on && 'active')}>
        <button type="button" aria-pressed={on} data-tooltip={repositories.join(', ')}
          onClick={() => onChange(toggleRepositorySet(selected, repositories))}>
          {set.name}
        </button>
        <button type="button" aria-label={`Delete set ${set.name}`} onClick={() => deleteRepositorySet(set.name)}>
          <Icon name="xmark" />
        </button>
      </span>
    );
  });
  const recentChips = recent.map(present).filter((repositories) => repositories.length).map((repositories) => (
    <span key={repositories.join('|')} className="new-task-set">
      <button type="button" data-tooltip={repositories.join(', ')} onClick={() => onChange(repositories)}>
        {repositories[0]}{repositories.length > 1 ? ` +${repositories.length - 1}` : ''}
      </button>
    </span>
  ));
  return (
    <div className="new-task-sets">
      {setChips.length > 0 && <div className="new-task-sets-row"><span>Sets</span>{setChips}</div>}
      {recentChips.length > 0 && <div className="new-task-sets-row"><span>Recent</span>{recentChips}</div>}
      <div className="new-task-sets-save">
        <input aria-label="Set name" placeholder="Name the selection, e.g. AI" value={name}
          onChange={(event) => setName(event.target.value)} />
        <button type="button" disabled={!name.trim() || selected.length === 0}
          data-tooltip="Pick repositories and name them to save a set" onClick={save}>
          Save set
        </button>
      </div>
    </div>
  );
}
