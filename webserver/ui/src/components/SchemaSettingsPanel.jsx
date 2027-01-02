import { useEffect, useRef, useState } from 'react';
import { fetchClaudeModels, fetchOpenRouterModels } from '../api.js';
import ModelPickerField from './settings/ModelPickerField.jsx';
import { useSchemaSectionDraft } from '../hooks/useSchemaSectionDraft.js';
import { useFieldHighlight } from '../hooks/useFieldHighlight.js';
import { sourceLabel } from '../utils/settingsSource.js';
import { fieldPlaceholder } from '../utils/fieldHelp.js';
import FieldInfoTip from './settings/FieldInfoTip.jsx';
import PanelMessage from './settings/PanelMessage.jsx';
import SchemaFieldsBlock from './settings/SchemaFieldsBlock.jsx';
import { schemaSelectOptions } from './settings/schemaSelectOptions.js';
import SettingConfirmDialog from './settings/SettingConfirmDialog.jsx';
import SettingsChoice from './settings/SettingsChoice.jsx';
import SettingsPanelHead from './settings/SettingsPanelHead.jsx';
import SettingsViewTabs, { useSettingsView } from './settings/SettingsViewTabs.jsx';

// Generic, schema-driven settings panel. One instance renders ONE
// section of the ``/api/all-settings`` schema (General, Claude
// agent, Sandbox, Security scanner, Email & Slack, OpenHands,
// Docker/infra, AWS). Field widgets are chosen from ``field.type``;
// ``warning`` / ``danger`` annotations render inline. The section's
// own ``warning`` renders as a banner (the Sandbox tab uses this).
//
// Writes go to ~/.kato/settings.json via POST /api/all-settings
// (server whitelists to the schema) — kato's only config file.
// Most keys are read at boot, so a save shows the restart banner; the
// server flags the ones that apply live (the review-comment switch) and
// the banner stays hidden for those.

export default function SchemaSettingsPanel({ sectionId, highlightKey = '' }) {
  const fieldsRef = useRef(null);
  const {
    loading, error, section, settingsFilePath,
    draft, setField, savedAt, saveBarProps, restartRequired,
  } = useSchemaSectionDraft(sectionId);

  // A field tagged with ``panel`` lives in a bespoke tab (see
  // SchemaFieldGroup) — skipping it here keeps it from rendering twice, with
  // two independent drafts fighting over one key.
  const ownFields = (section?.fields || []).filter((f) => !f.panel);
  const advanced = ownFields.filter((f) => f.advanced);
  const split = advanced.length > 0 && advanced.length < ownFields.length;
  const highlighted = ownFields.find((f) => f.key === highlightKey);
  const [view, setView] = useSettingsView(
    highlighted ? (highlighted.advanced ? 'advanced' : 'general') : '',
  );

  // When the operator jumps here from the settings search, scroll the matched
  // field into view and flash it so they spot the one they searched for.
  useFieldHighlight(fieldsRef, highlightKey, [sectionId, section, view]);

  if (loading) {
    return (
      <div className="settings-drawer-panel">
        <PanelMessage>Loading settings…</PanelMessage>
      </div>
    );
  }
  if (error) {
    return (
      <div className="settings-drawer-panel">
        <PanelMessage error>{error}</PanelMessage>
      </div>
    );
  }
  if (!section) {
    return (
      <div className="settings-drawer-panel">
        <PanelMessage>Unknown settings section.</PanelMessage>
      </div>
    );
  }

  return (
    <div className="settings-drawer-panel">
      <SettingsPanelHead title={section.title || section.label}>
        <p>
          {section.description}
          {' '}Saved to
          {' '}<code>{settingsFilePath || '~/.kato/settings.json'}</code>
          {' '}— kato&apos;s only config file.
        </p>
      </SettingsPanelHead>

      {section.warning && (
        <div className="settings-drawer-section-warning">
          ⚠ {section.warning}
        </div>
      )}

      {split && <SettingsViewTabs active={view} onSelect={setView} />}

      {/* One draft and one Save for both views. */}
      <SchemaFieldsBlock
        fields={ownFields}
        shows={split ? (f) => Boolean(f.advanced) === (view === 'advanced') : undefined}
        draft={draft}
        setField={setField}
        fieldsRef={fieldsRef}
        saveBarProps={saveBarProps}
        savedAt={savedAt}
        restartRequired={restartRequired}
      />
    </div>
  );
}


// Lazy, process-wide loaders for a field's ``datalist`` autocomplete source, so a
// large live catalogue (OpenRouter ships 300+ models) is fetched at most once and
// shared across every field/render that asks for it.
// Wrapped in arrows so the api.js export is only touched when a datalist field is
// actually rendered — tests that mock api.js without this export (and never open
// the OpenRouter field) don't trip vitest's missing-export guard at module load.
const DATALIST_LOADERS = {
  openrouter: () => fetchOpenRouterModels(),
  claude: () => fetchClaudeModels(),
};
const _datalistCache = {};
const _datalistPromises = {};

// Test-only: drop the memoised datalist results so a test can re-stub the loader.
export function resetDatalistCacheForTests() {
  for (const key of Object.keys(_datalistCache)) delete _datalistCache[key];
  for (const key of Object.keys(_datalistPromises)) delete _datalistPromises[key];
}

function loadDatalist(name) {
  if (_datalistCache[name]) {
    return Promise.resolve(_datalistCache[name]);
  }
  if (!_datalistPromises[name]) {
    const loader = DATALIST_LOADERS[name];
    _datalistPromises[name] = (loader ? loader() : Promise.resolve([]))
      .then((opts) => {
        _datalistCache[name] = Array.isArray(opts) ? opts : [];
        return _datalistCache[name];
      })
      .catch(() => (_datalistCache[name] = []));
  }
  return _datalistPromises[name];
}

// Exported for unit tests (datalist autocomplete + widget selection). Not a
// public component — render the panel, not this, in app code.
export function SchemaField({ field, value, onChange, disabledReason = '' }) {
  const isBool = field.type === 'bool';
  const isSelect = field.type === 'select';
  const isSecret = field.type === 'secret';
  const isNumber = field.type === 'number';
  const isTextarea = field.type === 'textarea';
  const boolChecked = String(value).toLowerCase() === 'true';

  // A live list behind the field: suggestions for a free-text field
  // (``field.datalist``, e.g. OpenRouter's catalogue) or the choices of a
  // picker (``field.picker``, e.g. the Claude models). Same loaders, same cache.
  const listSource = field.datalist || field.picker || '';
  const [datalistOptions, setDatalistOptions] = useState(
    () => (listSource ? _datalistCache[listSource] || [] : []),
  );
  const [listLoaded, setListLoaded] = useState(() => !!(listSource && _datalistCache[listSource]));
  useEffect(() => {
    if (!listSource) {
      return undefined;
    }
    let alive = true;
    loadDatalist(listSource).then((opts) => {
      if (alive) {
        setDatalistOptions(opts);
        setListLoaded(true);
      }
    });
    return () => { alive = false; };
  }, [listSource]);
  const datalistId = field.datalist ? `datalist-${field.key}` : undefined;

  // A value the schema wants confirmed first (``field.confirm.when``) waits
  // here until the operator says yes; Cancel leaves the setting as it was.
  const [pendingValue, setPendingValue] = useState(null);
  function change(next) {
    if (field.confirm && next === field.confirm.when) {
      setPendingValue(next);
      return;
    }
    onChange(next);
  }

  // The ⓘ tooltip carries the explanation AND the env-var name — the raw
  // key is not printed next to the label.
  const tipText = [
    field.help,
    field.warning && `⚠ ${field.warning}`,
    field.danger && `⛔ ${field.danger}`,
  ].filter(Boolean).join('\n\n');
  const options = isSelect ? schemaSelectOptions(field) : [];
  const hasIcons = options.some((option) => option.icon);
  const nativeOptions = hasIcons ? null : options.map((option) => {
    return <option key={option.value} value={option.value}>{option.label}</option>;
  });
  const selectControl = hasIcons ? (
    <SettingsChoice label={field.label} value={value} options={options} onChange={change} />
  ) : isSelect && (
    <select className="settings-drawer-input" value={value} onChange={(event) => change(event.target.value)}>
      {nativeOptions}
    </select>
  );
  const disabledHint = disabledReason
    ? <span className="settings-drawer-field-hint">{disabledReason}</span>
    : null;

  return (
    <>
    <label
      data-field-key={field.key}
      className={[
        'settings-drawer-field',
        field.danger ? 'is-danger' : '',
        isBool ? 'is-toggle-row' : '',
      ].filter(Boolean).join(' ')}
    >
      <span className="settings-drawer-field-label">
        <span className="settings-drawer-field-name">{field.label}</span>
        {field.source && (
          <span className={`settings-drawer-source source-${field.source}`}>
            {sourceLabel(field.source)}
          </span>
        )}
        <FieldInfoTip label={field.label} fieldKey={field.key} text={tipText} />
      </span>

      {isBool ? (
        <input
          type="checkbox"
          className="settings-drawer-toggle"
          checked={boolChecked}
          disabled={Boolean(disabledReason)}
          onChange={(e) => change(e.target.checked ? 'true' : 'false')}
        />
      ) : isSelect ? selectControl : field.picker ? (
        <ModelPickerField
          field={field}
          value={value}
          onChange={onChange}
          options={datalistOptions}
          loaded={listLoaded}
        />
      ) : isTextarea ? (
        // Multi-line prose (the standing instructions): spell-checked, unlike
        // the identifier-shaped single-line fields below.
        <textarea
          className="settings-drawer-input settings-prompt-textarea"
          value={value}
          onChange={(e) => onChange(e.target.value)}
          placeholder={field.placeholder || fieldPlaceholder(field.key)}
          maxLength={field.max_length || undefined}
          rows={10}
        />
      ) : (
        <input
          type={isSecret ? 'password' : (isNumber ? 'number' : 'text')}
          className="settings-drawer-input"
          value={value}
          onChange={(e) => onChange(e.target.value)}
          placeholder={(isSecret && value) ? '(set — paste to replace)' : (field.placeholder || fieldPlaceholder(field.key))}
          list={datalistId}
          spellCheck={false}
          autoComplete="off"
          autoCapitalize="off"
          autoCorrect="off"
        />
      )}
      {datalistId && (
        <datalist id={datalistId}>
          {datalistOptions.map((opt) => (
            <option key={opt.id} value={opt.id}>{opt.label}</option>
          ))}
        </datalist>
      )}

      {isTextarea && field.max_length > 0 && (
        <span className="settings-drawer-field-hint">
          {String(value).length.toLocaleString()} / {field.max_length.toLocaleString()} characters
        </span>
      )}
      {disabledHint}
      {field.warning && (
        <span className="settings-drawer-field-warning">⚠ {field.warning}</span>
      )}
      {field.danger && (
        <span className="settings-drawer-field-danger">⛔ {field.danger}</span>
      )}
    </label>
    {/* Outside the <label>: a click inside the popup must not reach the
        label and toggle the checkbox it wraps. */}
    {pendingValue !== null && (
      <SettingConfirmDialog
        field={field}
        onConfirm={() => { onChange(pendingValue); setPendingValue(null); }}
        onCancel={() => setPendingValue(null)}
      />
    )}
    </>
  );
}
