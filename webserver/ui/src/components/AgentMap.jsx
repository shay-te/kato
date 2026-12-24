import { useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useEscapeKey } from '../hooks/useEscapeKey.js';
import { useNowSeconds } from '../hooks/useNowSeconds.js';
import { outstandingBackgroundJobs } from '../utils/backgroundJobs.js';
import { countNoun } from '../utils/pluralize.js';
import { jobStatus, jobTitle, mapSummary, sessionDescription } from './agentMapHelpers.js';
import BackgroundJobDetails from './BackgroundJobDetails.jsx';
import Icon from './Icon.jsx';
import ModalShell from './ModalShell.jsx';

export default function AgentMap(props) {
  const [open, setOpen] = useState(false);
  const trigger = useRef(null);
  const keys = outstandingBackgroundJobs(props.backgroundJobs);
  const label = `Agent map · ${countNoun(keys.length, 'background task')}`;
  const badge = keys.length > 0 && <span className="agent-map-count">{keys.length}</span>;
  function close() {
    setOpen(false);
    trigger.current?.focus();
  }
  const dialog = open && createPortal(
    <AgentMapDialog {...props} keys={keys} onClose={close} />, document.body,
  );
  return (
    <>
      <button
        type="button" ref={trigger} className="agent-map-trigger tooltip-above tooltip-start"
        aria-label={label} aria-haspopup="dialog" aria-expanded={open}
        data-tooltip={label} onClick={() => { setOpen(true); }}
      >
        <Icon name="agent-map" />
        {badge}
      </button>
      {dialog}
    </>
  );
}

function AgentMapDialog(props) {
  const { keys, taskId, taskSummary, backgroundJobs, agentName, onClose } = props;
  const [selected, setSelected] = useState(null);
  const now = useNowSeconds(keys.length > 0);
  useEscapeKey(onClose);
  const jobs = backgroundJobs?.jobs;
  const active = selected && jobs?.[selected];
  const heading = active ? (
    <span className="agent-map-heading">
      <button type="button" className="adopt-session-close" autoFocus aria-label="Back to agent map" data-tooltip="Back to agent map"
        onClick={() => { setSelected(null); }}>
        <Icon name="chevron-left" />
      </button>
      <span className="agent-map-dot" />
      {jobTitle(active)}
    </span>
  ) : 'Agent map';
  const rows = !active && keys.map((key, index) => {
    const job = jobs[key];
    const focus = index === 0;
    const progress = job.progress && <span className="agent-map-progress">{job.progress}</span>;
    const indicator = job.taskId ? 'agent-map-dot' : 'agent-map-dot starting';
    return (
      <button type="button" className="agent-map-card" key={key} autoFocus={focus}
        onClick={() => { setSelected(key); }}>
        <span className={indicator} />
        <span className="agent-map-text">
          <strong>{jobTitle(job)}</strong>
          <small>{jobStatus(job, now, false)}</small>
          {progress}
        </span>
        <Icon name="chevron-right" />
      </button>
    );
  });
  const summary = taskSummary || taskId;
  const body = active ? (
    <BackgroundJobDetails key={active.taskId} taskId={taskId} job={active} now={now} />
  ) : (
    <>
      <div className="agent-map-card">
        <span className="agent-map-root"><Icon name="agent-map" /></span>
        <span>{summary}<small>{sessionDescription(props)}</small></span>
      </div>
      <div className="agent-map-summary">{mapSummary(keys.length, agentName)}</div>
      {rows}
    </>
  );
  return (
    <ModalShell ariaLabel="Agent map" title={heading} extraClass="agent-map" onClose={onClose}>
      <div className="agent-map-body">{body}</div>
    </ModalShell>
  );
}
