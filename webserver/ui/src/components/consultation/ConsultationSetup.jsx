import { useEffect, useId, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { fetchClaudeModels, fetchModels } from '../../api.js';
import { useEscapeKey } from '../../hooks/useEscapeKey.js';
import { cx } from '../../utils/cx.js';
import { chatAgentIcon } from '../../utils/settingsNavGroups.js';
import { backendLabel } from '../AgentBackendChip.jsx';
import Icon from '../Icon.jsx';
import ModalShell from '../ModalShell.jsx';
import SettingsChoice from '../settings/SettingsChoice.jsx';
import { consultationSetupReason } from './consultationOptions.js';

function Participant({ row, agents, number, master, onMaster, onUpdate, onRemove, radioName, loadModels }) {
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
  const selected = row.id === master;
  const removeLabel = `Remove model ${number}`;
  return (
    <div className={cx('consultation-participant', selected && 'is-lead')}>
      <label className="consultation-field">
        Agent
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
      <label className="consultation-lead">
        <input type="radio" name={radioName} aria-label={`Use model ${number} as lead`}
          checked={selected} onChange={() => onMaster(row.id)} />
        Lead model
      </label>
      <button type="button" className="consultation-remove" aria-label={removeLabel} title={removeLabel}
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
  const [master, setMaster] = useState(() => rows[state?.master]?.id);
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
  const radioName = useId();
  useEscapeKey(onClose);

  function update(id, changes) {
    setRows((current) => current.map((row) => row.id === id ? { ...row, ...changes } : row));
  }

  function remove(id) {
    if (id === master) { setMaster(undefined); }
    setRows((current) => current.filter((row) => row.id !== id));
  }

  function save(event) {
    event.preventDefault();
    onSave({
      participants: rows.map(({ backend, model }) => ({ backend, model: model.trim() })),
      master: rows.findIndex((row) => row.id === master),
    });
  }

  function add() {
    const id = nextId.current++;
    setRows((current) => [...current, { backend: '', model: '', id }]);
  }

  const reason = consultationSetupReason(rows, master, backends);
  const agents = [{ value: '', label: 'Choose agent' }, ...backends.map((backend) => ({
    value: backend, label: backendLabel(backend), icon: chatAgentIcon(backend),
  }))];
  const blocked = busy || !!reason;
  const rowsView = rows.map((row, index) => {
    return <Participant key={row.id} row={row} number={index + 1} agents={agents}
      master={master} onMaster={setMaster} onUpdate={update} onRemove={remove}
      radioName={radioName} loadModels={loadModels.current} />;
  });
  const feedback = error && <p className="consultation-feedback" role="alert">{error}</p>;
  const saveTitle = busy ? 'Saving this consultation.' : reason;
  const title = <span className="consultation-title"><Icon name="chat-line" /> Multi Chat Consultant</span>;
  return createPortal(
    <ModalShell title={title} ariaLabel="Multi Chat Consultant" onClose={onClose} extraClass="consultation-modal">
      <form className="consultation-form" onSubmit={save}>
        <div className="consultation-config">
          <p className="consultation-intro">Each model answers independently. The lead model combines their replies into one answer.</p>
          <div className="consultation-participants">{rowsView}</div>
          <button type="button" className="plan-action" onClick={add}>
            <Icon name="plus" /> Add model
          </button>
          {feedback}
        </div>
        <div className="consultation-actions">
          <p className="consultation-guidance" role="status">{saveTitle}</p>
          <button type="submit" className="plan-action is-primary" disabled={blocked} title={saveTitle}>
            <Icon name="check" /> Save and open chat
          </button>
        </div>
      </form>
    </ModalShell>,
    document.body,
  );
}
