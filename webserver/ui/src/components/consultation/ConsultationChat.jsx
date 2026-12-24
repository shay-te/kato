import { useEffect, useRef, useState } from 'react';
import { submitOnShortcut } from '../../utils/submitShortcut.js';
import { scrollToBottom } from '../../utils/scrollUtils.js';
import Icon, { BusyIcon } from '../Icon.jsx';
import CopyResponseButton from '../CopyResponseButton.jsx';
import { StickyPrompt } from '../EventLog.jsx';
import MarkdownContent from '../MarkdownContent.jsx';
import AgentPlanLimits from './AgentPlanLimits.jsx';
import ConsultationProgress from './ConsultationProgress.jsx';
import DelphiDecisions from './DelphiDecisions.jsx';
import ConsultationTitle from './ConsultationTitle.jsx';
import { consultationModelLabel, consultationQuestionBlock } from './consultationOptions.js';
import { isUsageLimitError } from '../../utils/agentPlanLimits.js';

function ConsultationTurn({ turn, onSavePlan, onReview, busy, running, workspaceReady }) {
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

  const delphi = Array.isArray(turn.decisions);
  const visibleReplies = delphi ? turn.replies.filter((reply) => reply.error) : turn.replies;
  const replyList = visibleReplies.map((reply) => {
    const label = consultationModelLabel(reply);
    const limits = isUsageLimitError(reply.error) && <AgentPlanLimits backend={reply.backend} />;
    const content = reply.error ? (
      <>
        <p className="consultation-reply-error">{reply.error}</p>
        {limits}
      </>
    ) : (
      <>
        <MarkdownContent>{reply.text}</MarkdownContent>
        <CopyResponseButton label={`reply from ${label}`} getText={() => reply.text} />
      </>
    );
    const icon = reply.error ? 'warning' : 'chat-line';
    return (
      <details key={`${reply.backend}:${reply.model}`}>
        <summary><Icon name={icon} /> {label}</summary>
        <div className="consultation-reply-body">{content}</div>
      </details>
    );
  });
  const revised = !!turn.review_of;
  const repliesLabel = delphi ? 'Unavailable models' : revised ? 'Model critiques' : 'Individual replies';
  const replies = replyList.length > 0 && (
    <details className="consultation-replies">
      <summary>{repliesLabel} ({replyList.length})</summary>
      {replyList}
    </details>
  );
  const progressLabel = delphi ? 'Running Delphi review' : revised ? 'Reviewing the draft' : 'Consulting the selected models';
  const progress = turn.pending && (
    <ConsultationProgress progress={turn.progress} label={progressLabel} />
  );
  const error = turn.error && <p className="consultation-feedback" role="alert">{turn.error}</p>;
  const saveTitle = workspaceReady ? undefined : 'Prepare the task workspace before saving a plan.';
  const saveLabel = confirm ? 'Replace plan.md' : 'Save as plan';
  const author = !delphi && turn.master && <p className="consultation-meta">Synthesized by {consultationModelLabel(turn.master)}</p>;
  const reviewTitle = !workspaceReady
    ? 'Prepare the task workspace before reviewing this answer.'
    : running || busy
      ? 'Wait for the current consultation to finish or stop it first.'
      : 'Run a Delphi round with the original models to find agreement and open questions.';
  const reviewHeading = delphi ? 'Delphi review' : 'Review round';
  const prompt = revised ? <p className="consultation-question">{reviewHeading}</p>
    : <StickyPrompt text={turn.question} epoch={turn.asked_at} scrollport=".consultation-transcript" />;
  const decisions = turn.decisions?.length > 0 && <DelphiDecisions decisions={turn.decisions} />;
  const changes = turn.changes && (
    <div className="consultation-changes">
      <strong>What changed</strong>
      <MarkdownContent>{turn.changes}</MarkdownContent>
    </div>
  );
  const answer = turn.answer && (
    <>
      {author}
      {changes}
      <MarkdownContent>{turn.answer}</MarkdownContent>
      <div className="consultation-answer-actions">
        <CopyResponseButton getText={() => turn.answer} />
        <button type="button" className="plan-action" data-tooltip={reviewTitle}
          disabled={busy || running || !workspaceReady} onClick={() => onReview(turn.id)}>
          <Icon name="loop" /> Review again
        </button>
        <button type="button" className="plan-action" onClick={savePlan} disabled={busy || !workspaceReady}
          data-tooltip={saveTitle}>
          <Icon name="notes" /> {saveLabel}
        </button>
      </div>
    </>
  );
  const savedMessage = saved && <span className="consultation-saved" role="status"> Saved to plan.md</span>;

  return (
    <article className="chat-turn consultation-turn">
      {prompt}
      {progress}
      {error}
      {decisions}
      {answer}
      {savedMessage}
      {replies}
    </article>
  );
}

export default function ConsultationChat({ consultation, onPlanSaved, onEditModels }) {
  const { state, workspaceReady, error, busy, act } = consultation;
  const [question, setQuestion] = useState('');
  const [stopping, setStopping] = useState(false);
  const transcript = useRef(null);
  const running = !!state?.running;
  const blockedReason = consultationQuestionBlock(consultation, question);
  const submitBlocked = !!blockedReason;

  useEffect(() => {
    if (!running) { setStopping(false); }
    scrollToBottom(transcript.current);
  }, [running, state?.turns.length]);

  async function send(event) {
    event.preventDefault();
    if (submitBlocked) { return; }
    const result = await act({ method: 'POST', body: { question } });
    if (result?.ok) { setQuestion(''); }
  }

  function onQuestionKeyDown(event) {
    submitOnShortcut(event, () => { event.currentTarget.form.requestSubmit(); });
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

  function review(turnId) {
    return act({ method: 'POST', body: { review_of: turnId } });
  }

  function rename(name) {
    return act({ method: 'PATCH', body: { name } });
  }

  const turnList = state.turns.map((turn) => {
    return <ConsultationTurn key={turn.id} turn={turn} onSavePlan={savePlan} onReview={review}
      busy={busy} running={running} workspaceReady={workspaceReady} />;
  });
  const modelNames = state.participants.map(consultationModelLabel).join(', ');
  const modelsLine = modelNames ? `${state.participants.length} models: ${modelNames}` : '0 models';
  const intro = !turnList.length && <p>Ask for a plan, compare approaches, or request a second opinion.</p>;
  const issue = error || (!workspaceReady && blockedReason);
  const feedback = issue && <p className="consultation-feedback" role="alert">{issue}</p>;
  const submitTitle = blockedReason || 'Ask the selected models (Cmd+Enter or Ctrl+Enter).';
  const action = running ? (
    <button type="button" className="plan-action is-danger" onClick={stop} disabled={busy || stopping}
      data-tooltip="Stop this consultation and cancel outstanding model calls.">
      <BusyIcon busy={stopping} idle="stop" /> Stop
    </button>
  ) : (
    <button type="submit" className="plan-action is-primary" disabled={submitBlocked} data-tooltip={submitTitle}
      aria-keyshortcuts="Meta+Enter Control+Enter">
      <BusyIcon busy={busy} idle="send" /> Ask models
    </button>
  );

  return (
    <section className="consultation-chat" aria-label="Consultation chat">
      <ConsultationTitle name={state.name} busy={busy} running={running} onRename={rename}
        onEditModels={onEditModels} />
      <div className="consultation-transcript" ref={transcript}>
        <p className="consultation-meta"><Icon name="check-double" /> {modelsLine}</p>
        {intro}
        {turnList}
      </div>
      <form className="consultation-compose" onSubmit={send}>
        {feedback}
        <textarea className="settings-drawer-input" value={question} onChange={(event) => setQuestion(event.target.value)}
          onKeyDown={onQuestionKeyDown}
          placeholder="Ask your consultants…" aria-label="Question for consultants" rows={2} maxLength={24000} />
        {action}
      </form>
    </section>
  );
}
