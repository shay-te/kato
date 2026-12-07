import { useEffect, useRef, useState } from 'react';
import Icon, { BusyIcon } from '../Icon.jsx';
import MarkdownContent from '../MarkdownContent.jsx';
import { consultationModelLabel } from './consultationOptions.js';

function ConsultationTurn({ turn, onSavePlan, busy, workspaceReady }) {
  const [confirm, setConfirm] = useState(false);
  const [saved, setSaved] = useState(false);

  async function savePlan() {
    const result = await onSavePlan(turn.id, confirm);
    if (result?.ok) {
      setSaved(true);
      setConfirm(false);
    } else if (result?.status === 409 && workspaceReady) {
      setConfirm(true);
    }
  }

  const replyList = turn.replies.map((reply) => {
    const label = consultationModelLabel(reply);
    const content = reply.error ? <p>{reply.error}</p> : <MarkdownContent>{reply.text}</MarkdownContent>;
    const icon = reply.error ? 'warning' : 'chat-line';
    return (
      <details key={`${reply.backend}:${reply.model}`}>
        <summary><Icon name={icon} /> {label}</summary>
        {content}
      </details>
    );
  });
  const replies = replyList.length > 0 && (
    <details className="consultation-replies">
      <summary>Individual replies ({replyList.length})</summary>
      {replyList}
    </details>
  );
  const progress = turn.pending && (
    <p role="status"><Icon name="spinner" spin /> Consulting the selected models</p>
  );
  const error = turn.error && <p className="consultation-feedback" role="alert">{turn.error}</p>;
  const saveTitle = workspaceReady ? undefined : 'Prepare the task workspace before saving a plan.';
  const saveLabel = confirm ? 'Replace plan.md' : 'Save as plan';
  const author = turn.master && <p className="consultation-meta">Synthesized by {consultationModelLabel(turn.master)}</p>;
  const answer = turn.answer && (
    <>
      {author}
      <MarkdownContent>{turn.answer}</MarkdownContent>
      <button type="button" className="plan-action" onClick={savePlan} disabled={busy || !workspaceReady}
        title={saveTitle}>
        <Icon name="notes" /> {saveLabel}
      </button>
    </>
  );
  const savedMessage = saved && <span className="consultation-saved" role="status"> Saved to plan.md</span>;

  return (
    <article className="consultation-turn">
      <p className="consultation-question">{turn.question}</p>
      {progress}
      {error}
      {answer}
      {savedMessage}
      {replies}
    </article>
  );
}

export default function ConsultationChat({ consultation, onPlanSaved }) {
  const { state, workspaceReady, error, busy, act } = consultation;
  const [question, setQuestion] = useState('');
  const [stopping, setStopping] = useState(false);
  const latest = useRef(null);
  const running = !!state?.running;

  useEffect(() => {
    if (!running) { setStopping(false); }
    latest.current?.scrollIntoView?.({ block: 'nearest' });
  }, [running, state?.turns.length]);

  async function send(event) {
    event.preventDefault();
    const result = await act({ method: 'POST', body: { question } });
    if (result?.ok) { setQuestion(''); }
  }

  async function stop() {
    setStopping(true);
    const result = await act({ method: 'DELETE' });
    if (!result?.ok) { setStopping(false); }
  }

  async function savePlan(turnId, replace) {
    const result = await act({ method: 'POST', plan: true, body: { turn_id: turnId, replace } });
    if (result?.ok) { onPlanSaved?.(); }
    return result;
  }

  const master = consultationModelLabel(state.participants[state.master]);
  const turnList = state.turns.map((turn) => {
    return <ConsultationTurn key={turn.id} turn={turn} onSavePlan={savePlan} busy={busy} workspaceReady={workspaceReady} />;
  });
  const intro = !turnList.length && <p>Ask for a plan, compare approaches, or request a second opinion.</p>;
  const issue = error || (!workspaceReady && 'Prepare the task workspace before asking a question.');
  const feedback = issue && <p className="consultation-feedback" role="alert">{issue}</p>;
  const submitBlocked = busy || !workspaceReady || !question.trim();
  const submitTitle = !workspaceReady ? 'Prepare the task workspace before asking a question.' : 'Enter a question to consult the models.';
  const action = running ? (
    <button type="button" className="plan-action is-danger" onClick={stop} disabled={busy || stopping}
      title="Stop this consultation and cancel outstanding model calls.">
      <BusyIcon busy={stopping} idle="stop" /> Stop
    </button>
  ) : (
    <button type="submit" className="plan-action is-primary" disabled={submitBlocked} title={submitTitle}>
      <BusyIcon busy={busy} idle="send" /> Ask models
    </button>
  );

  return (
    <section className="consultation-chat" aria-label="Consultation chat">
      <div className="consultation-transcript">
        <p className="consultation-meta"><Icon name="check-double" /> Lead model {master} · {state.participants.length} models</p>
        {intro}
        {turnList}
        <div ref={latest} />
      </div>
      <form className="consultation-compose" onSubmit={send}>
        {feedback}
        <textarea className="settings-drawer-input" value={question} onChange={(event) => setQuestion(event.target.value)}
          placeholder="Ask your consultants…" aria-label="Question for consultants" rows={2} maxLength={24000} />
        {action}
      </form>
    </section>
  );
}
