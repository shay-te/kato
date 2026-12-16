import { useTicketState } from '../hooks/useTicketState.js';

export default function TicketStateSelect({ session, onChanged }) {
  const { current, choices, change, busy, disabled, tooltip, showCurrent } = useTicketState(session, onChanged);
  const label = current || 'Status';
  const placeholder = showCurrent && <option disabled value={current}>{label}</option>;
  const options = choices.map((state) => {
    return <option key={state} value={state}>{state}</option>;
  });
  return (
    <select
      className="pill-select"
      aria-label="Task status"
      aria-busy={busy}
      title={tooltip}
      value={current}
      disabled={disabled}
      onChange={(event) => change(event.target.value)}
    >
      {placeholder}
      {options}
    </select>
  );
}
