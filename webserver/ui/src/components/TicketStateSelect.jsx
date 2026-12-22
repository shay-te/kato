import { useTicketState } from '../hooks/useTicketState.js';
import SettingsChoice from './settings/SettingsChoice.jsx';

export default function TicketStateSelect({ session, onChanged }) {
  const { current, options, change, busy, disabled, tooltip } = useTicketState(session, onChanged);
  return (
    <SettingsChoice
      label="Task status"
      triggerClassName="pill-select"
      options={options}
      value={current}
      busy={busy}
      disabled={disabled}
      tooltip={tooltip}
      onChange={change}
    />
  );
}
