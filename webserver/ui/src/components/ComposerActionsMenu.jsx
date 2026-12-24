import { useRef, useState } from 'react';
import { commandsForBackend } from '../constants/claudeCommands.js';
import { filterSkills } from '../utils/agentSkills.js';
import { cx } from '../utils/cx.js';
import { useDismissOnOutsidePointerOrEscape } from '../hooks/useDismissOnOutsidePointerOrEscape.js';

/**
 * The composer's actions palette — everything that isn't needed on every
 * message, behind one `/` button.
 *
 * The toolbar used to carry a pill per setting (model, effort, ultracode,
 * plan, view-plan…). That row cannot survive a narrow chat pane: the pills
 * are fixed-width, so they overflowed the capsule and drew on top of each
 * other. Widening the pane is not a fix — the pane is resizable by design.
 *
 * So the bar keeps only what you touch per message (attach, this menu, the
 * agent mode, send) and everything else moves in here, grouped and showing
 * its current value on the right — the same shape Claude Code uses.
 */
export default function ComposerActionsMenu({
  agentBackend = '',
  onRun,
  disabled = false,
  models = [],
  selectedModel = '',
  modelIsNonDefault = false,
  onModelChange,
  effortLevels = [],
  selectedEffort = '',
  onEffortChange,
  remoteControl = null,
  onRemoteControlChange,
  skills = null,
  onPickSkill,
}) {
  const [open, setOpen] = useState(false);
  const [confirming, setConfirming] = useState('');
  const [skillQuery, setSkillQuery] = useState('');
  const rootRef = useRef(null);

  function close() {
    setOpen(false);
    setConfirming('');
    setSkillQuery('');
  }

  function pickSkill(name) {
    close();
    if (typeof onPickSkill === 'function') { onPickSkill(`/${name}`); }
  }

  useDismissOnOutsidePointerOrEscape(open, close, rootRef);

  function pick(entry) {
    if (entry.destructive && confirming !== entry.command) {
      setConfirming(entry.command);
      return;
    }
    close();
    if (typeof onRun === 'function') { onRun(entry.command); }
  }

  const hasModelRow = models.length > 0 || effortLevels.length > 0;
  const fixedCommands = commandsForBackend(agentBackend);
  const commands = open && fixedCommands.map((entry) => {
    const armed = confirming === entry.command;
    const name = cx('composer-actions-item', entry.destructive && 'is-destructive', armed && 'is-confirming');
    const description = armed
      ? 'Click again to confirm — this erases the conversation.'
      : entry.disabledReason || entry.description;
    return (
      <button
        key={entry.command}
        type="button"
        role="menuitem"
        className={name}
        disabled={!!entry.disabledReason}
        data-tooltip={entry.disabledReason}
        onClick={() => { pick(entry); }}
      >
        <span className="composer-actions-item-name">{entry.command}</span>
        <span className="composer-actions-item-desc">{description}</span>
      </button>
    );
  });

  return (
    <div className="composer-actions-menu" ref={rootRef}>
      <button
        type="button"
        className={`composer-actions-trigger tooltip-above tooltip-start ${open ? 'is-open' : ''}`}
        data-tooltip={modelIsNonDefault
          ? 'Actions — this task is pinned to a model that is NOT your default.'
          : 'Actions — commands, model, reasoning effort, and Remote Control.'}
        aria-label="Actions"
        aria-haspopup="menu"
        aria-expanded={open}
        disabled={disabled}
        onClick={() => (open ? close() : setOpen(true))}
      >
        <span aria-hidden="true">/</span>
        {modelIsNonDefault && (
          <span className="composer-actions-trigger-dot" aria-hidden="true" />
        )}
      </button>
      {open && (
        <div className="composer-actions-popover" role="menu">
          <div className="composer-actions-section">Commands</div>
          {commands}

          <SkillsSection
            agentBackend={agentBackend}
            skills={skills}
            hidden={fixedCommands.map((entry) => entry.command)}
            query={skillQuery}
            onQuery={setSkillQuery}
            onPick={pickSkill}
          />

          {hasModelRow && (
            <>
              <div className="composer-actions-section">Model</div>
              {models.length > 0 && (
                <div className={`composer-actions-row${
                  modelIsNonDefault ? ' is-override' : ''
                }`}>
                  <span className="composer-actions-row-label">
                    Model
                    {modelIsNonDefault && (
                      <span className="composer-actions-override-flag">
                        not your default
                      </span>
                    )}
                  </span>
                  <select
                    className="composer-actions-select"
                    aria-label="Select model"
                    value={selectedModel}
                    onChange={(e) => onModelChange && onModelChange(e.target.value)}
                  >
                    {models.map((m) => (
                      <option key={m.id} value={m.id}>{m.label}</option>
                    ))}
                    {/* A model the catalog does not list — a release pinned by
                        a ``kato:model:<family>:<version>`` tag, or the pinned
                        safeguard fallback. Without an option of its own the
                        <select> shows the FIRST entry, i.e. a model that will
                        not actually run. */}
                    {selectedModel && !models.some((m) => m.id === selectedModel) && (
                      <option key={selectedModel} value={selectedModel}>{selectedModel}</option>
                    )}
                  </select>
                </div>
              )}
              {effortLevels.length > 0 && (
                <div className="composer-actions-row">
                  <span className="composer-actions-row-label">Effort</span>
                  <select
                    className="composer-actions-select"
                    aria-label="Select reasoning effort"
                    value={selectedEffort}
                    onChange={(e) => onEffortChange && onEffortChange(e.target.value)}
                  >
                    {effortLevels.map((level) => (
                      <option key={level} value={level}>{level}</option>
                    ))}
                  </select>
                </div>
              )}
            </>
          )}

          {remoteControl && (
            <>
              <div className="composer-actions-section">Remote Control</div>
              <div className="composer-actions-row">
                <span className="composer-actions-row-label">
                  Remote Control
                </span>
                <select
                  className="composer-actions-select"
                  aria-label="Remote Control"
                  value={remoteControl.enabled ? 'on' : 'off'}
                  disabled={!!remoteControl.busy}
                  onChange={(e) => (
                    onRemoteControlChange && onRemoteControlChange(e.target.value === 'on')
                  )}
                >
                  <option value="off">Off</option>
                  <option value="on">On</option>
                </select>
              </div>
              <p className="composer-actions-note">
                {remoteControlNote(remoteControl)}
              </p>
              {remoteControl.enabled && remoteControl.session_url && (
                <a
                  className="composer-actions-link"
                  href={remoteControl.session_url}
                  target="_blank"
                  rel="noreferrer noopener"
                >
                  Open this session on another device →
                </a>
              )}
            </>
          )}
        </div>
      )}
    </div>
  );
}

const SKILL_SEARCH_FROM = 7;

function skillsNote(agentBackend, skills) {
  const backend = String(agentBackend || '').trim().toLowerCase();
  if (backend && backend !== 'claude') { return 'Skills run in Claude chats. Switch to the Claude tab to use one.'; }
  if (skills === null) { return 'Skills show here once Claude has started in this chat.'; }
  if (!skills.length) {
    return 'No skills installed. Add one from a GitHub link in Settings → Skills.';
  }
  return 'Puts the skill in your message. Add what it should work on, then send. Add or update skills in Settings → Skills.';
}

// The skills this chat's Claude can run (its own init event). A skill
// usually takes words after it, so a pick fills the composer, never sends.
export function SkillsSection({ agentBackend, skills, hidden = [], query, onQuery, onPick }) {
  const backend = String(agentBackend || '').trim().toLowerCase();
  const usable = (!backend || backend === 'claude') && Array.isArray(skills)
    ? skills.filter((name) => !hidden.includes(`/${name}`))
    : null;
  const shown = usable ? filterSkills(usable, query) : [];
  return (
    <>
      <div className="composer-actions-section">
        Skills{usable && usable.length ? ` · ${usable.length}` : ''}
      </div>
      <p className="composer-actions-note">{skillsNote(agentBackend, usable)}</p>
      {usable && usable.length >= SKILL_SEARCH_FROM && (
        <input
          type="search"
          className="composer-actions-search"
          aria-label="Search skills"
          placeholder="Search skills"
          value={query}
          onChange={(event) => onQuery(event.target.value)}
          autoFocus
        />
      )}
      {usable && usable.length > 0 && (
        <div className="composer-actions-skills" role="group" aria-label="Skills">
          {shown.map((name) => (
            <button
              key={name}
              type="button"
              role="menuitem"
              className="composer-actions-item composer-actions-skill"
              onClick={() => { onPick(name); }}
            >
              <span className="composer-actions-item-name">/{name}</span>
            </button>
          ))}
          {!shown.length && <p className="composer-actions-note">No skill matches “{query}”.</p>}
        </div>
      )}
    </>
  );
}

// One line under the toggle, and the only place the operator learns what the
// switch actually did. It has to distinguish three states that look identical
// from a boolean: bridged now, on-but-waiting-for-the-next-message (an idle
// tab has no subprocess to bridge), and refused.
export function remoteControlNote(remoteControl) {
  // Enabling is a network round trip through the CLI and can take tens of
  // seconds. Without this the select just locked and the note kept showing
  // the OLD state, which reads as the toggle having done nothing.
  if (remoteControl.busy) {
    return remoteControl.enabled ? 'Connecting…' : 'Disconnecting…';
  }
  if (remoteControl.error) { return remoteControl.error; }
  if (!remoteControl.enabled) {
    return 'This session stays on this machine.';
  }
  if (remoteControl.live) {
    return 'Live — pick this chat up in the Claude app or at claude.ai/code. '
      + 'It keeps running here.';
  }
  return 'On — the chat connects when you send your next message.';
}
