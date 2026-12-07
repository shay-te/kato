import { hasTicketStates, ticketStateOptions } from '../utils/ticketStateFilter.js';

// The status dropdown: "All", or one state of the tasks' tickets (YouTrack /
// Jira / local), each with how many tasks are in it. Used by the tasks menu and the Delete tasks dialog —
// ``className`` places it in each.
export default function TicketStateFilter({
  sessions, value, onChange, className = 'tabs-state-filter', disabled = false,
}) {
  const available = hasTicketStates(sessions, value);
  const tooltip = available
    ? 'Show only the tasks whose ticket is in one status (YouTrack / Jira), or all of them'
    : 'Ticket statuses are unavailable. All tasks are shown.';
  const choices = ticketStateOptions(sessions, value).map((option) => {
    return (
      <option key={option.value || '__all__'} value={option.value}>
        {`${option.label} (${option.count})`}
      </option>
    );
  });
  return (
    <select
      className={`pill-select ${className}`}
      disabled={disabled || !available}
      aria-label="Show the tasks in one status"
      title={tooltip}
      value={value}
      onChange={(event) => onChange(event.target.value)}
    >
      {choices}
    </select>
  );
}
