// Repository picks worth keeping: the operator's named sets, and the last
// selections tasks were created with. Kept in this browser.
import { useSyncExternalStore } from 'react';
import { createPreferenceStore } from '../../utils/createPreferenceStore.js';

export const RECENT_LIMIT = 5;

function ids(values) {
  return Array.isArray(values) ? values.filter((id) => typeof id === 'string' && id) : [];
}

const _store = createPreferenceStore({
  key: 'kato.repositorySets.v1',
  defaults: { sets: [], recent: [] },
  coerce: (parsed) => ({
    sets: (Array.isArray(parsed?.sets) ? parsed.sets : [])
      .map((set) => ({ name: String(set?.name || '').trim(), repositories: ids(set?.repositories) }))
      .filter((set) => set.name && set.repositories.length),
    recent: (Array.isArray(parsed?.recent) ? parsed.recent : [])
      .map(ids).filter((selection) => selection.length).slice(0, RECENT_LIMIT),
  }),
});

const sameSelection = (a, b) => a.length === b.length && a.every((id) => b.includes(id));

export function rememberRepositorySelection(repositories) {
  const picked = ids(repositories);
  if (!picked.length) { return; }
  const state = _store.read();
  const others = state.recent.filter((selection) => !sameSelection(selection, picked));
  _store.write({ ...state, recent: [picked, ...others] });
}

// Saving under an existing name replaces that set.
export function saveRepositorySet(name, repositories) {
  const state = _store.read();
  const others = state.sets.filter((set) => set.name !== name.trim());
  _store.write({ ...state, sets: [...others, { name, repositories }] });
}

export function deleteRepositorySet(name) {
  const state = _store.read();
  _store.write({ ...state, sets: state.sets.filter((set) => set.name !== name) });
}

// A set is added to the selection; clicked again while all in, taken out.
export function toggleRepositorySet(selected, repositories) {
  if (repositories.every((id) => selected.includes(id))) {
    return selected.filter((id) => !repositories.includes(id));
  }
  return [...selected, ...repositories.filter((id) => !selected.includes(id))];
}

export function useRepositorySets() {
  return useSyncExternalStore(_store.subscribe, _store.read, _store.read);
}

export function _resetRepositorySets() {
  _store.reset();
}
