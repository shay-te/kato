import { useEffect, useState } from 'react';
import { addSkill, removeSkill, updateSkill } from '../api.js';
import { skillsStore, useSkills } from '../stores/skillsStore.js';
import { toast } from '../stores/toastStore.js';
import { otherSkillGroups, skillResults, skillTimes } from '../utils/skillText.js';
import SettingConfirmDialog from './settings/SettingConfirmDialog.jsx';
import SettingsPanelBody from './settings/SettingsPanelBody.jsx';
import SettingsPanelHead from './settings/SettingsPanelHead.jsx';
import SettingsSectionHead from './settings/SettingsSectionHead.jsx';
import PanelMessage from './settings/PanelMessage.jsx';
import { BusyIcon } from './Icon.jsx';

const ADD = (url, name) => ({ name, verb: 'Add', call: (confirmed) => addSkill(url, confirmed), status: 'added' });
const UPDATE = ({ name }) => ({ name, verb: 'Update', call: (confirmed) => updateSkill(name, confirmed) });

// Settings → Skills: the skills Claude can use, and adding / updating the ones
// that live on GitHub. Skills change at their source, so kato ships none: the
// operator links to one and presses Update when they want its newest version.
export default function SkillsSettingsPanel() {
  const { skills, error } = useSkills();
  const [url, setUrl] = useState('');
  const [working, setWorking] = useState('');
  const [problems, setProblems] = useState([]);
  // A skill that can run things waits here for the operator's OK, with the
  // steps still to do after it.
  const [ask, setAsk] = useState(null);
  const [removing, setRemoving] = useState('');
  useEffect(() => { skillsStore.refresh(); }, []);

  const added = (skills || []).filter((skill) => skill.source === 'github');
  const others = otherSkillGroups(skills);
  const busy = !!working;

  // One step after another: the skills file is one, and an OK can be needed at any step.
  async function run(steps, { results = [], confirmed = false } = {}) {
    setProblems([]);
    for (const [index, step] of steps.entries()) {
      setWorking(step.name);
      // eslint-disable-next-line no-await-in-loop
      const { ok, status, body, error: failure } = await step.call(confirmed && index === 0);
      if (status === 409 && body?.reasons) {
        setWorking('');
        setAsk({ step: { ...step, name: body.name }, reasons: body.reasons, rest: steps.slice(index + 1), results });
        return;
      }
      if (ok) { skillsStore.set(body.skills); }
      results.push(ok
        ? { name: body.name, status: step.status || body.status }
        : { name: step.name, error: body?.error || failure || 'it could not be done' });
    }
    setWorking('');
    const { done, failed } = skillResults(results);
    setProblems(failed);
    if (done) { toast.show({ kind: failed.length ? 'warning' : 'success', title: 'Skills', message: done }); }
    if (results.some((entry) => entry.status === 'added')) { setUrl(''); }
  }

  function add(event) {
    event.preventDefault();
    if (url.trim() && !busy) { run([ADD(url.trim(), 'That link')]); }
  }

  async function remove(name) {
    setRemoving('');
    setProblems([]);
    setWorking(name);
    const { ok, body, error: failure } = await removeSkill(name);
    setWorking('');
    if (ok) {
      skillsStore.set(body.skills);
      toast.show({ kind: 'info', title: 'Skills', message: `Removed ${name}.` });
    } else {
      setProblems([`${name}: ${body?.error || failure || 'it could not be removed'}`]);
    }
  }

  return (
    <div className="settings-drawer-panel">
      <SettingsPanelHead title="Skills">
        <p>
          Instructions Claude can follow in any chat. Type <code>/</code> in the
          message box to use one. They are saved for Claude Code on this
          computer, so they work there too.
        </p>
      </SettingsPanelHead>
      <SettingsSectionHead title="Add from GitHub" />
      <form className="settings-skills-add" onSubmit={add}>
        <input
          type="url"
          className="settings-drawer-input"
          aria-label="Link to the skill on GitHub"
          placeholder="https://github.com/owner/repository/blob/main/…/SKILL.md"
          value={url}
          onChange={(event) => setUrl(event.target.value)}
        />
        <button type="submit" className="settings-drawer-action-primary" disabled={busy || !url.trim()}>
          {working === 'That link' ? 'Adding…' : 'Add'}
        </button>
      </form>
      <p className="settings-drawer-field-hint">
        Open the skill&apos;s SKILL.md on GitHub and copy the address. Only add
        skills you trust: Claude does what they say.
      </p>
      {problems.map((problem) => <PanelMessage key={problem} error>{problem}</PanelMessage>)}
      <SettingsPanelBody loading={!skills && !error} error={skills ? '' : error} loadingMessage="Reading your skills…">
        <div className="settings-skills-group-head">
          <SettingsSectionHead title={`From GitHub · ${added.length}`} />
          <button
            type="button"
            className="settings-drawer-action-secondary"
            disabled={busy || !added.length}
            data-tooltip={added.length ? 'Get the newest version of every skill below.' : 'Add a skill first.'}
            onClick={() => run(added.map(UPDATE))}
          >
            Update all
          </button>
        </div>
        {!added.length && <PanelMessage>None yet. Paste a link above to add your first.</PanelMessage>}
        {added.map((skill) => (
          <SkillCard
            key={skill.name}
            skill={skill}
            busy={busy}
            working={working === skill.name}
            onUpdate={() => run([UPDATE(skill)])}
            onRemove={() => setRemoving(skill.name)}
            onAddMissing={() => run(skill.missing.map((need) => ADD(need.url, need.name)))}
          />
        ))}
        {others.length > 0 && (
          <SettingsSectionHead title="Also on this computer">
            <p className="settings-drawer-field-hint">
              Not added here, so they are updated where they came from.
            </p>
          </SettingsSectionHead>
        )}
        {others.map(([label, group]) => (
          <details key={label} className="settings-skills-others">
            <summary>{`${label} · ${group.length}`}</summary>
            <ul>
              {group.map((skill) => (
                <li key={skill.name}>
                  <span className="settings-skill-name">/{skill.name}</span>
                  <SkillTimes skill={skill} />
                  <span className="settings-skill-description">{skill.description}</span>
                </li>
              ))}
            </ul>
          </details>
        ))}
      </SettingsPanelBody>
      {ask && (
        <SettingConfirmDialog
          field={{
            label: ask.step.name,
            confirm: {
              title: `${ask.step.verb} “${ask.step.name}”?`,
              lead: 'Before you say yes:',
              effects: ask.reasons,
              confirm_label: `${ask.step.verb} it`,
            },
          }}
          onConfirm={() => { setAsk(null); run([ask.step, ...ask.rest], { results: ask.results, confirmed: true }); }}
          onCancel={() => { setAsk(null); run(ask.rest, { results: ask.results }); }}
        />
      )}
      {removing && (
        <SettingConfirmDialog
          field={{
            label: removing,
            confirm: {
              title: `Remove “${removing}”?`,
              lead: 'It is deleted from this computer, for Claude Code too. You can add it again from its link.',
              confirm_label: 'Remove it',
            },
          }}
          onConfirm={() => remove(removing)}
          onCancel={() => setRemoving('')}
        />
      )}
    </div>
  );
}

function SkillTimes({ skill }) {
  return skillTimes(skill, Date.now() / 1000).map((time) => (
    <span key={time.text} data-tooltip={time.title}>{time.text}</span>
  ));
}

function SkillCard({ skill, busy, working, onUpdate, onRemove, onAddMissing }) {
  const needs = skill.missing.map((need) => need.name).join(', ');
  return (
    <section className="settings-skill" aria-label={skill.name}>
      <div className="settings-skill-text">
        <span className="settings-skill-name">/{skill.name}</span>
        <span className="settings-skill-description">{skill.description}</span>
        <span className="settings-skill-meta">
          <a href={skill.url} target="_blank" rel="noreferrer noopener">{skill.source_label}</a>
          <SkillTimes skill={skill} />
        </span>
        {needs && (
          <span className="settings-skill-needs">
            {`It uses skills you do not have: ${needs}. `}
            <button type="button" className="settings-drawer-action-secondary" disabled={busy} onClick={onAddMissing}>
              Add them
            </button>
          </span>
        )}
      </div>
      <div className="settings-skill-buttons">
        <button type="button" className="settings-drawer-action-secondary" disabled={busy} onClick={onUpdate}>
          <BusyIcon busy={working} idle="refresh" /> Update
        </button>
        <button type="button" className="settings-drawer-action-secondary" disabled={busy} onClick={onRemove}>
          Remove
        </button>
      </div>
    </section>
  );
}
