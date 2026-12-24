import { SchemaField } from '../SchemaSettingsPanel.jsx';

export default function PromptInstructions({ field, value, onChange }) {
  const custom = Boolean(value.trim());
  const badge = custom ? 'Custom' : 'Built-in';
  const badgeClass = custom ? 'settings-drawer-source source-custom' : 'settings-drawer-source source-default';
  const changed = value !== (field.value ?? '');
  const source = changed ? '' : field.source;
  const additional = { ...field, source, label: 'Additional instructions' };
  const pending = changed && <span className="settings-drawer-source">Unsaved</span>;
  return (
    <details className="settings-instructions">
      <summary>
        {field.label}
        <span className={badgeClass}>{badge}</span>
        {pending}
      </summary>
      <p className="settings-drawer-field-group-help">{field.help}</p>
      <details className="settings-prompt-preview">
        <summary>View built-in prompt</summary>
        <pre>{field.prompt_preview}</pre>
      </details>
      <SchemaField field={additional} value={value} onChange={onChange} />
    </details>
  );
}
