import { delphiDecisionGroups } from './consultationOptions.js';

const POSITIONS = { support: 'Support', oppose: 'Oppose', insufficient: 'Insufficient evidence' };

function Decision({ decision }) {
  const counts = `${decision.support} support · ${decision.oppose} oppose · ${decision.insufficient} insufficient · ${decision.missing} missing`;
  const reasons = decision.reasons.map(({ position, reason }, index) => {
    return <li key={index}><strong>{POSITIONS[position]}</strong> {reason}</li>;
  });
  const rationale = reasons.length > 0 && (
    <details>
      <summary>View reasoning</summary>
      <ul>{reasons}</ul>
    </details>
  );
  return (
    <li>
      <div>{decision.proposal}</div>
      <small>{counts}</small>
      {rationale}
    </li>
  );
}

export default function DelphiDecisions({ decisions }) {
  const groups = delphiDecisionGroups(decisions).map(({ status, title, decisions: groupDecisions }) => {
    const items = groupDecisions.map((decision) => {
      return <Decision key={decision.id} decision={decision} />;
    });
    return (
      <section key={status} className={`consultation-decisions is-${status}`}>
        <h4>{title}</h4>
        <ul>{items}</ul>
      </section>
    );
  });
  return <div aria-label="Delphi decisions">{groups}</div>;
}
