// The skills on this computer (``GET /api/skills``): one copy for Settings →
// Skills, the ``/`` menu and the message box's ``/`` popup, so a skill added in
// one shows in the others at once. Read when asked, never polled.

import { useSyncExternalStore } from 'react';
import { fetchSkills } from '../api.js';
import { createPubSub } from './pubsub.js';

let _state = Object.freeze({ skills: null, error: '' });
const _pubsub = createPubSub(() => _state);

function _set(next) {
  _state = Object.freeze({ ..._state, ...next });
  _pubsub.emit();
}

export const skillsStore = {
  subscribe: _pubsub.subscribe,
  // ``skills`` is null until the first answer; a failed read keeps the last one.
  get() { return _state; },
  set(skills) { _set({ skills: Array.isArray(skills) ? skills : [], error: '' }); },
  async refresh() {
    try {
      skillsStore.set((await fetchSkills()).skills);
    } catch (err) {
      _set({ error: err?.message || String(err) });
    }
  },
  resetForTests() { _set({ skills: null, error: '' }); },
};

export function useSkills() {
  return useSyncExternalStore(skillsStore.subscribe, skillsStore.get, skillsStore.get);
}
