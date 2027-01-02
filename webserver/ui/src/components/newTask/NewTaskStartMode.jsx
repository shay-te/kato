import { START_MODE, START_MODE_OPTIONS } from './newTaskHelpers.js';

// How the task starts once its repositories are cloned. Plan is first and the
// default. Same radio cards as Chat settings.
// Each card says which kato tag it puts on the task, if any. ``chatAgent``: a
// non-default agent gets no instructions to report it is done, so autopilot
// could never press Done there.
export default function NewTaskStartMode({ value, onChange, chatAgent = '' }) {
  const options = START_MODE_OPTIONS.map((option) => {
    const checked = value === option.value;
    const unavailable = Boolean(chatAgent) && option.value === START_MODE.AUTOPILOT;
    return (
      <label
        key={option.value}
        className="chat-settings-option"
        data-tooltip={unavailable ? 'Autopilot needs the default agent (Claude)' : undefined}
      >
        <input
          type="radio"
          name="new-task-start-mode"
          value={option.value}
          checked={checked && !unavailable}
          disabled={unavailable}
          onChange={() => onChange(option.value)}
        />
        <span className="chat-settings-option-text">
          <span className="chat-settings-option-label">{option.label}</span>
          <span className="chat-settings-option-hint">{option.hint}</span>
          <span className="chat-settings-option-hint">
            {option.tag ? <>Kato tag: <code>{option.tag}</code></> : 'No kato tag'}
          </span>
        </span>
      </label>
    );
  });
  return (
    <fieldset className="chat-settings-fieldset new-task-section">
      <legend className="chat-settings-legend">Start in</legend>
      {options}
    </fieldset>
  );
}
