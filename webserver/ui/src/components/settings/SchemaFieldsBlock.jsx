import { SchemaField } from '../SchemaSettingsPanel.jsx';
import PromptInstructions from './PromptInstructions.jsx';
import SettingsActions from './SettingsActions.jsx';
import SettingsSectionHead from './SettingsSectionHead.jsx';
import RestartBanner from './RestartBanner.jsx';
import { groupSchemaFields } from './schemaFieldGroups.js';

// The rows-plus-save-bar half of a schema settings panel: the field widgets,
// the Save/Revert bar, and the "restart kato" banner the last save asked for.
//
// Shared by the generic per-section panel (SchemaSettingsPanel) and the
// lifted-field group a bespoke tab embeds (SchemaFieldGroup) — the two differ
// only in WHICH fields they pass in, so the rendering lives once.
export default function SchemaFieldsBlock({
  fields, draft, setField, fieldsRef, saveBarProps, savedAt, restartRequired,
  showActions = true,
  // Which of ``fields`` are on screen; a hidden one can still be depended on.
  shows = () => true,
}) {
  const shown = fields.filter(shows);
  const groups = Array.from(groupSchemaFields(shown), ([title, groupFields]) => {
    const controls = groupFields.map((field) => {
      const dependency = fields.find((other) => other.key === field.requires_saved_field);
      const dependencyChanged = dependency && draft[dependency.key] !== dependency.value;
      const disabledReason = dependencyChanged
        ? `Save the ${dependency.label.toLowerCase()} to check whether this option is available.`
        : field.disabled_reason;
      const Control = field.prompt_preview ? PromptInstructions : SchemaField;
      const value = draft[field.key] ?? '';
      const onChange = (next) => { setField(field.key, next); };
      return (
        <Control key={field.key} field={field} value={value} onChange={onChange} disabledReason={disabledReason} />
      );
    });
    if (!title) {
      return <div key={title} className="settings-drawer-fields">{controls}</div>;
    }
    return (
      <section key={title} className="settings-drawer-field-group" aria-label={title}>
        <SettingsSectionHead title={title} />
        <div className="settings-drawer-fields">{controls}</div>
      </section>
    );
  });

  return (
    <>
      <div ref={fieldsRef}>{groups}</div>

      {showActions && <SettingsActions {...saveBarProps} />}

      <RestartBanner show={savedAt && restartRequired} />
    </>
  );
}
