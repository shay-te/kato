import { useEffect, useState } from 'react';
import { fetchAgentPlanLimits } from '../../api.js';
import { planLimitRows, planLimitsAge, tryAgainText } from '../../utils/agentPlanLimits.js';

// Under a model the Consultant could not use because of a usage limit: how much
// of its plan is left and when to try again, as far as the agent tells.
// Asked once when shown; a failed question shows nothing.
export default function AgentPlanLimits({ backend }) {
  const [answer, setAnswer] = useState(null);

  useEffect(() => {
    let live = true;
    fetchAgentPlanLimits(backend)
      .then((result) => { if (live) { setAnswer(result); } })
      .catch(() => {});
    return () => { live = false; };
  }, [backend]);

  if (!answer) { return null; }
  const tryAgain = tryAgainText(answer.limits);
  const rows = planLimitRows(answer.limits);
  const age = planLimitsAge(answer.limits);
  return (
    <div className="consultation-plan-limits">
      {tryAgain && <p className="consultation-plan-limits-retry">{tryAgain}</p>}
      {rows.length > 0 && (
        <dl>
          {rows.map((row) => (
            <div key={row.label}>
              <dt>{row.label}</dt>
              <dd>
                {row.used !== undefined && (
                  <span className={`usage-bar${row.used >= 100 ? ' is-used-up' : ''}`} aria-hidden="true">
                    <span className="usage-bar-fill" style={{ width: `${row.used}%` }} />
                  </span>
                )}
                {row.detail}
              </dd>
            </div>
          ))}
        </dl>
      )}
      {age && <p className="consultation-plan-limits-note">{age}</p>}
      {answer.note && <p className="consultation-plan-limits-note">{answer.note}</p>}
    </div>
  );
}
