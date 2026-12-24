// Settings → Skills against a small in-memory server at the fetch edge: the
// panel, the store and the api module are the real ones.
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';

import SkillsSettingsPanel from './SkillsSettingsPanel.jsx';
import { skillsStore } from '../stores/skillsStore.js';
import { toast } from '../stores/toastStore.js';

const link = (name) => `https://github.com/o/r/blob/main/${name}/SKILL.md`;
const github = (name, extra = {}) => ({
  name, description: `${name} does things`, typed: true, source: 'github', source_label: 'o/r', url: link(name),
  updated_at: Date.now() / 1000 - 7200, checked_at: Date.now() / 1000, changed_at: null, cautions: [], missing: [], ...extra,
});
let skills;
let asked;
let answers;

function answer(status, body) {
  return Promise.resolve({ ok: status < 400, status, statusText: '', json: async () => body });
}

beforeEach(() => {
  skillsStore.resetForTests();
  skills = [];
  asked = [];
  answers = {};
  vi.spyOn(toast, 'show').mockImplementation(() => {});
  vi.stubGlobal('fetch', vi.fn((url, init = {}) => {
    const sent = init.body ? JSON.parse(init.body) : {};
    const method = init.method || 'GET';
    if (method === 'GET') { return answer(200, { skills }); }
    const name = method === 'POST' && sent.url ? sent.url.split('/').at(-2) : url.split('/')[3];
    asked.push([method, name, !!sent.confirmed]);
    const scripted = answers[name]?.(sent);
    if (scripted) { return answer(...scripted); }
    skills = method === 'DELETE' ? skills.filter((s) => s.name !== name)
      : [...skills.filter((s) => s.name !== name), github(name)];
    return answer(200, { name, status: 'updated', skills });
  }));
});
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); });

const card = (name) => screen.findByRole('region', { name });
const paste = (url) => {
  fireEvent.change(screen.getByLabelText('Link to the skill on GitHub'), { target: { value: url } });
  fireEvent.click(screen.getByRole('button', { name: 'Add' }));
};

describe('Settings → Skills', () => {
  test('a pasted link becomes a card with when it was updated', async () => {
    render(<SkillsSettingsPanel />);
    expect(await screen.findByText(/None yet/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Update all' })).toBeDisabled();
    paste(link('tdd'));
    const added = await card('tdd');
    expect(within(added).getByText('Updated 2h ago')).toBeInTheDocument();
    expect(within(added).getByRole('link', { name: 'o/r' })).toHaveAttribute('href', link('tdd'));
    expect(screen.getByLabelText('Link to the skill on GitHub')).toHaveValue('');
    expect(toast.show).toHaveBeenCalledWith(expect.objectContaining({ kind: 'success', message: 'Added tdd.' }));
  });

  test('a refused link says why and stays in the box', async () => {
    answers.tdd = () => [400, { error: 'There is no SKILL.md at that link any more.' }];
    render(<SkillsSettingsPanel />);
    paste(link('tdd'));
    expect(await screen.findByText(/There is no SKILL.md at that link/)).toBeInTheDocument();
    expect(screen.getByLabelText('Link to the skill on GitHub')).toHaveValue(link('tdd'));
    expect(toast.show).not.toHaveBeenCalled();
  });

  test('a skill with scripts is added only after a yes', async () => {
    answers.tdd = (sent) => (sent.confirmed ? null : [409, { name: 'tdd', reasons: ['It comes with scripts: run.sh'] }]);
    render(<SkillsSettingsPanel />);
    paste(link('tdd'));
    expect(await screen.findByText('It comes with scripts: run.sh')).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'tdd' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Add it' }));
    await card('tdd');
    expect(asked).toEqual([['POST', 'tdd', false], ['POST', 'tdd', true]]);
  });

  test('Update all goes on past a skill you said no to, and past a failure', async () => {
    skills = [github('a'), github('b'), github('c')];
    answers.a = () => [409, { name: 'a', reasons: ['You changed its files'] }];
    answers.b = () => [400, { error: 'moved' }];
    answers.c = () => [200, { name: 'c', status: 'newest', skills }];
    render(<SkillsSettingsPanel />);
    await card('a');
    fireEvent.click(screen.getByRole('button', { name: 'Update all' }));
    await screen.findByText('You changed its files');
    fireEvent.click(document.querySelector('#setting-confirm-modal .adopt-session-cancel'));
    expect(await screen.findByText('b: moved')).toBeInTheDocument();
    expect(asked).toEqual([['POST', 'a', false], ['POST', 'b', false], ['POST', 'c', false]]);
    expect(toast.show).toHaveBeenCalledWith(expect.objectContaining({ kind: 'warning', message: 'Already the newest: c.' }));
  });

  test('the skills it needs are added together', async () => {
    skills = [github('a', { missing: [{ name: 'x', url: link('x') }, { name: 'y', url: link('y') }] })];
    render(<SkillsSettingsPanel />);
    expect(within(await card('a')).getByText(/It uses skills you do not have: x, y/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Add them' }));
    await waitFor(() => expect(asked).toEqual([['POST', 'x', false], ['POST', 'y', false]]));
    await card('y');
  });

  test('Remove asks first', async () => {
    skills = [github('a')];
    render(<SkillsSettingsPanel />);
    fireEvent.click(within(await card('a')).getByRole('button', { name: 'Remove' }));
    expect(asked).toEqual([]);
    fireEvent.click(screen.getByRole('button', { name: 'Remove it' }));
    await waitFor(() => expect(screen.queryByRole('region', { name: 'a' })).toBeNull());
    expect(asked).toEqual([['DELETE', 'a', false]]);
  });

  test('skills from elsewhere are listed without buttons', async () => {
    skills = [{ name: 'figma:use', description: 'Draw', typed: true, source: 'plugin', source_label: 'Plugin figma', updated_at: 5 }];
    render(<SkillsSettingsPanel />);
    expect(await screen.findByText('Plugin figma · 1')).toBeInTheDocument();
    expect(screen.getByText('/figma:use')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Remove' })).toBeNull();
  });
});
