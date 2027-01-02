import { beforeEach, describe, expect, test } from 'vitest';
import {
  _resetRepositorySets, rememberRepositorySelection, saveRepositorySet, toggleRepositorySet,
} from './repositorySetStore.js';

const stored = () => JSON.parse(window.localStorage.getItem('kato.repositorySets.v1'));

describe('repository sets', () => {
  beforeEach(() => { window.localStorage.clear(); _resetRepositorySets(); });

  test('keeps the last 5 different selections, newest first', () => {
    for (const id of ['a', 'b', 'c', 'd', 'e', 'f', 'c']) { rememberRepositorySelection([id]); }
    expect(stored().recent).toEqual([['c'], ['f'], ['e'], ['d'], ['b']]);
  });

  test('saving a name again replaces the set', () => {
    saveRepositorySet('AI', ['a']);
    saveRepositorySet('AI', ['a', 'b']);
    expect(stored().sets).toEqual([{ name: 'AI', repositories: ['a', 'b'] }]);
  });

  test('a set is added to the selection, and taken out on a second click', () => {
    expect(toggleRepositorySet(['x'], ['a', 'x'])).toEqual(['x', 'a']);
    expect(toggleRepositorySet(['x', 'a', 'y'], ['a', 'x'])).toEqual(['y']);
  });
});
