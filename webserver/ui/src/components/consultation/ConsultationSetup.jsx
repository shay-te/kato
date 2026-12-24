import { useEffect, useId, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { fetchClaudeModels, fetchModels } from '../../api.js';
import { useAgentSignedOut } from '../../hooks/useAgentSignedOut.js';
import { useEscapeKey } from '../../hooks/useEscapeKey.js';
import { signedOutText } from '../../utils/quickStart.js';
import { chatAgentIcon } from '../../utils/settingsNavGroups.js';
import { backendLabel } from '../AgentBackendChip.jsx';
import Icon from '../Icon.jsx';
import ModalShell from '../ModalShell.jsx';
import SettingsChoice from '../settings/SettingsChoice.jsx';
import { consultationSetupReason } from './consultationOptions.js';

function Participant({ row, agents, number, onUpdate, onRemove, loadModels }) {
  const listId = useId();
  const [models, setModels] = useState([]);

  useEffect(() => {
    setModels([]);
    if (!row.backend) { return undefined; }
    let active = true;
    loadModels(row.backend).then((choices) => {
      if (active) { setModels(choices); }
    });
    return () => { active = false; };
  }, [row.backend, loadModels]);

  const suggestions = models.map(({ id, label }) => {
    return <option key={id} value={id} label={label} />;
  });
  const removeLabel = `Remove model ${number}`;
  const { signedOut, loginCommand } = useAgentSignedOut(row.backend, !!row.backend);
  const signedOutNote = signedOut && signedOutText(row.backend, loginCommand);
  const warning = signedOutNote && (
    <span className="consultation-signed-out" role="img" aria-label={signedOutNote} data-tooltip={signedOutNote}>
      <Icon name="warning" />
    </span>
  );
  return (
    <div className="consultation-participant">
      <label className="consultation-field">
        <span className="consultation-field-label">Agent {warning}</span>
        <SettingsChoice label={`Agent ${number}`} value={row.backend} options={agents}
          onChange={(backend) => onUpdate(row.id, { backend, model: '' })} />
      </label>
      <label className="consultation-field">
        Model version
        <input className="settings-drawer-input" aria-label={`Model version ${number}`}
          list={listId} value={row.model} placeholder="Configured default"
          onChange={(event) => onUpdate(row.id, { model: event.target.value })} />
        <datalist id={listId}>{suggestions}</datalist>
      </label>
      <button type="button" className="consultation-remove" aria-label={removeLabel} data-tooltip={removeLabel}
        onClick={() => onRemove(row.id)}>
        <Icon name="trash" />
      </button>
    </div>
  );
}

export default function ConsultationSetup({ state, backends, busy, error, onClose, onSave }) {
  const [rows, setRows] = useState(() => {
    const previous = state?.participants || [];
    const initial = previous.length ? previous : [{ backend: '', model: '' }, { backend: '', model: '' }];
    return initial.map((row, index) => ({ ...row, id: index }));
  });
  const nextId = useRef(rows.length);
  const catalogs = useRef(new Map());
  const loadModels = useRef((backend) => {
    if (!catalogs.current.has(backend)) {
      const models = backend === 'claude'
        ? fetchClaudeModels()
        : fetchModels(false, backend).then((body) => body?.models || []);
      catalogs.current.set(backend, models.catch(() => []));
    }
    return catalogs.current.get(backend);
  });
  useEscapeKey(onClose);

  function update(id, changes) {
    setRows((current) => current.map((row) => row.id === id ? { ...row, ...changes } : row));
  }

  function remove(id) {
    setRows((current) => current.filter((row) => row.id !== id));
  }

  function save(event) {
    event.preventDefault();
    onSave({
      participants: rows.map(({ backend, model }) => ({ backend, model: model.trim() })),
    });
  }

  function add() {
    const id = nextId.current++;
    setRows((current) => [...current, { backend: '', model: '', id }]);
  }

  const reason = consultationSetupReason(rows, backends);
  const agents = [{ value: '', label: 'Choose agent' }, ...backends.map((backend) => ({
    value: backend, label: backendLabel(backend), icon: chatAgentIcon(backend),
  }))];
  const blocked = busy || !!reason;
  const rowsView = rows.map((row, index) => {
    return <Participant key={row.id} row={row} number={index + 1} agents={agents}
      onUpdate={update} onRemove={remove} loadModels={loadModels.current} />;
  });
  const feedback = error && <p className="consultation-feedback" role="alert">{error}</p>;
  const saveTitle = busy ? 'Saving this consultation.' : reason;
  const editing = !!state?.participants?.length;
  const title = <span className="consultation-title"><Icon name="chat-line" /> Multi Chat Consultant</span>;
  const intro = editing
    ? 'Add, remove or switch the models consulted. Your questions and answers stay; earlier answers keep the models that wrote them.'
    : 'Choose the models that will answer independently and vote on decisions in Delphi reviews.';
  const submitLabel = editing ? 'Save models' : 'Save and open chat';
  return createPortal(
    <ModalShell title={title} ariaLabel="Multi Chat Consultant" onClose={onClose} extraClass="consultation-modal">
      <form className="consultation-form" onSubmit={save}>
        <div className="consultation-config">
          <p className="consultation-intro">{intro}</p>
          <div className="consultation-participants">{rowsView}</div>
          <button type="button" className="plan-action" onClick={add}>
            <Icon name="plus" /> Add model
          </button>
          {feedback}
        </div>
        <div className="consultation-actions">
          <p className="consultation-guidance" role="status">{saveTitle}</p>
          <button type="submit" className="plan-action is-primary" disabled={blocked} data-tooltip={saveTitle}>
            <Icon name="check" /> {submitLabel}
          </button>
        </div>
      </form>
    </ModalShell>,
    document.body,
  );
}
