import Icon from '../Icon.jsx';
import { useNowSeconds } from '../../hooks/useNowSeconds.js';
import { consultationProgressView } from '../../utils/consultationProgress.js';
import { consultationModelLabel } from './consultationOptions.js';

const STATE_ICONS = { waiting: 'dot', working: 'spinner', done: 'check', failed: 'warning' };

// While a round runs: its steps, and one row per model of the current step
// with a bar, so the operator sees which models finished and which still work.
export default function ConsultationProgress({ progress, label }) {
  const now = useNowSeconds(true);
  const view = consultationProgressView(progress, now);
  if (!view) {
    return <p role="status"><Icon name="spinner" spin /> {label}</p>;
  }
  return (
    <section className="consultation-progress" role="status" aria-label={label}>
      <header className="consultation-progress-head">
        <strong>{view.title}</strong>
        {view.count && <span>{view.count}</span>}
      </header>
      <ol className="consultation-progress-steps">
        {view.steps.map((step) => (
          <li key={step.key} className={`is-${step.status}`} data-tooltip={step.title} aria-label={step.title} />
        ))}
      </ol>
      <ul className="consultation-progress-models">
        {view.models.map((model, index) => (
          <li key={`${model.backend}:${model.model}:${index}`} className={`is-${model.state}`}>
            <Icon name={STATE_ICONS[model.state] || 'dot'} spin={model.state === 'working'} />
            <span className="consultation-progress-name">{consultationModelLabel(model)}</span>
            <span className="consultation-progress-state" data-tooltip={model.error || undefined}>{model.status}</span>
            <span className="consultation-progress-bar" aria-hidden="true"><span /></span>
          </li>
        ))}
      </ul>
    </section>
  );
}
