import { useEffect, useState } from 'react';
import { useSettingsResource } from '../hooks/useSettingsResource.js';
import { useRestartingSave } from '../hooks/useRestartingSave.js';
import {
  connectionFixes, isSecretKey, isWorkflowField, isProviderScopeField, buildDraftFor, editableProviderFieldKeys,
  orderedFieldKeys, orderedProviders, providerOptionLabel,
} from '../utils/providerFields.js';
import { sourceLabel } from '../utils/settingsSource.js';
import { humanizeFieldKey, fieldPlaceholder } from '../utils/fieldHelp.js';
import { credentialGuideFor } from '../utils/credentialGuides.js';
import {
  credentialKeysFor,
  isCredentialSourceKey,
  usesDiscoveredCredential,
} from '../utils/credentialSourceFields.js';
import FieldInfoTip from './settings/FieldInfoTip.jsx';
import CredentialGuide from './settings/CredentialGuide.jsx';
import CredentialSourcePicker from './settings/CredentialSourcePicker.jsx';
import SettingsPanelBody from './settings/SettingsPanelBody.jsx';
import SettingsPanelHead from './settings/SettingsPanelHead.jsx';
import SettingsSectionHead from './settings/SettingsSectionHead.jsx';
import SettingsActions from './settings/SettingsActions.jsx';
import SettingsChoice from './settings/SettingsChoice.jsx';
import ConnectionTest from './settings/ConnectionTest.jsx';
import SettingsViewTabs, { useSettingsView } from './settings/SettingsViewTabs.jsx';
import { recheckConnections } from '../api.js';
import { SAVE_TO_APPLY, recheckOutcome } from '../utils/connectionRecheck.js';

// Shared credentials panel for the "Task provider" and "Git provider"
// settings tabs — they were ~90% identical (same state shape, fetch +
// draft seeding, dirty diff, save-with-restart, and field-list JSX). The
// only real differences are the API fns, the label map, the default
// provider, the header/select copy, and whether the panel also writes
// the *active* provider: Task provider does (it sets which platform kato
// polls); Git provider infers the host from each repo's remote URL, so
// it only edits creds. ``includeActive`` toggles that one branch.
//
// ``description`` is the lead sentence(s) of the header copy (a node);
// the shared "saved to <path>" tail is appended here. ``testFn`` (optional)
// adds "Test connection", which tests what the form holds BEFORE Save.
export default function ProviderCredentialsPanel({
  fetchFn,
  updateFn,
  labels,
  defaultProvider,
  title,
  description,
  selectLabel,
  selectHint,
  loadingMessage,
  includeActive = false,
  testFn = null,
}) {
  const [meta, setMeta] = useState({
    active: '', supported: [], providers: {}, settingsFilePath: '',
  });
  const [selected, setSelected] = useState('');
  const [draft, setDraft] = useState({});
  const [view, setView] = useSettingsView();

  const { loading, error, refresh } = useSettingsResource(fetchFn, (body) => {
    // Set-up hosts first, so the tab opens on one the operator uses.
    const supported = orderedProviders(body.supported, body.providers);
    const active = includeActive
      ? String(body.active || supported[0] || defaultProvider)
      : '';
    const fallback = includeActive ? active : (supported[0] || defaultProvider);
    setMeta({
      active,
      supported,
      providers: body.providers || {},
      settingsFilePath: String(body.settings_file_path || ''),
    });
    setSelected((current) => current || fallback);
    setDraft(buildDraftFor(body.providers || {}, selected || fallback));
  });

  // Re-seed the draft from the chosen provider's server values whenever
  // the operator switches providers in the dropdown.
  useEffect(() => {
    if (!selected) { return; }
    setDraft(buildDraftFor(meta.providers, selected));
  }, [selected, meta.providers]);

  const isDirty = Object.entries(draft).some(([key, value]) => {
    const serverValue = meta.providers?.[selected]?.fields?.[key]?.value || '';
    return value !== serverValue;
  }) || (includeActive && selected && selected !== meta.active);

  // A good test and a save both go through kato's ONE apply-and-recheck
  // (connection_recheck.py): kato restarts with saved settings, or checks
  // again — and the banner follows that same outcome.
  const [applied, setApplied] = useState(null);
  const applyNow = async () => setApplied(recheckOutcome(await recheckConnections()));
  const { saving, save } = useRestartingSave(
    () => updateFn(includeActive
      ? { active: selected, provider: selected, fields: draft }
      : { provider: selected, fields: draft }),
    {
      onSaved: () => { refresh(); applyNow(); },
      successMessage: 'Saved — kato is putting it to work.',
      useServerMessage: false,
    },
  );

  const provider = meta.providers?.[selected];
  const fields = provider?.fields || {};
  const sharedConnection = Boolean(provider?.shared_git_fields?.length);
  // The credential source is picker-owned, never a typed input; and the
  // token input only appears when the operator chose to paste one.
  const credentialKeys = credentialKeysFor(selected);
  const isPasting = !usesDiscoveredCredential(draft[credentialKeys.source]);
  // In the server's order (most needed first); the optional workflow states
  // folded away below the connection test.
  const visibleFieldKeys = orderedFieldKeys(provider?.order, editableProviderFieldKeys(provider)).filter((key) => (
    !isCredentialSourceKey(key) && !(!isPasting && key === credentialKeys.token)
  ));
  const connectionFieldKeys = visibleFieldKeys.filter((key) => !isWorkflowField(key) && !isProviderScopeField(key));
  const scopeFieldKeys = visibleFieldKeys.filter(isProviderScopeField);
  const workflowFieldKeys = visibleFieldKeys.filter(isWorkflowField);
  const renderField = (key) => (
    <ProviderField
      key={key}
      fieldKey={key}
      field={fields[key] || {}}
      provider={selected}
      value={draft[key] || ''}
      onChange={(value) => setDraft((current) => ({ ...current, [key]: value }))}
    />
  );
  const connectionFields = sharedConnection ? (
    <SettingsSectionHead title="Shared connection">
      <p className="settings-drawer-field-group-help">
        Edit this host’s credentials and repository details in Settings → Git provider.
        Connection tests use those credentials with the current task filters.
      </p>
    </SettingsSectionHead>
  ) : (
    <>
      <CredentialSourcePicker
        provider={selected}
        providerLabel={labels[selected] || selected}
        value={draft[credentialKeys.source] || ''}
        onChange={(id) => setDraft((current) => ({
          ...current, [credentialKeys.source]: id,
        }))}
      />
      {isPasting && (
        <CredentialGuide
          guide={credentialGuideFor(selected)}
          settingsFilePath={meta.settingsFilePath}
        />
      )}
    </>
  );
  const connectionTitle = !sharedConnection && scopeFieldKeys.length
    ? <SettingsSectionHead title="Connection" />
    : null;
  const scopeTitle = includeActive ? 'Task filters' : 'Repository defaults';
  const scopeFields = scopeFieldKeys.length ? (
    <section className="settings-drawer-field-group" aria-label={scopeTitle}>
      <SettingsSectionHead title={scopeTitle} />
      <div className="settings-drawer-fields">{scopeFieldKeys.map(renderField)}</div>
    </section>
  ) : null;
  const providerOptions = meta.supported.map((name) => ({
    value: name,
    label: providerOptionLabel(name, labels, meta.providers),
    icon: name === 'local' ? 'board' : name,
  }));
  const providerValue = includeActive ? (selected || meta.active) : selected;
  const hasAdvanced = workflowFieldKeys.length > 0;
  const onAdvanced = hasAdvanced && view === 'advanced';

  return (
    <div className="settings-drawer-panel">
      <SettingsPanelHead title={title}>
        <p>
          {description}
          {' '}<code>{meta.settingsFilePath || '~/.kato/settings.json'}</code>
          {' '}— kato&apos;s only config file.
        </p>
      </SettingsPanelHead>

      <SettingsPanelBody loading={loading} error={error} loadingMessage={loadingMessage}>
        <>
          <label className="settings-drawer-field">
            <span className="settings-drawer-field-label">{selectLabel}</span>
            <SettingsChoice label={selectLabel} value={providerValue} options={providerOptions} onChange={setSelected} />
            <span className="settings-drawer-field-hint">{selectHint}</span>
          </label>

          {/* At the top (operator's ask): test what the form holds, before Save,
              without scrolling past every field first. */}
          {testFn && (
            <ConnectionTest
              key={selected}
              label={labels[selected] || selected}
              test={() => testFn({ provider: selected, fields: draft })}
              fixesFor={(text) => connectionFixes(selected, text)}
              onApply={(fix) => setDraft((current) => ({ ...current, [fix.key]: fix.value }))}
              onConnected={() => (isDirty ? setApplied(SAVE_TO_APPLY) : applyNow())}
            />
          )}
          {applied && (
            <p className={`connection-apply connection-apply--${applied.kind}`} role="status">{applied.text}</p>
          )}

          {hasAdvanced
            ? <SettingsViewTabs active={view} onSelect={setView} />
            : <div className="settings-drawer-divider" />}

          <div hidden={onAdvanced}>
            {connectionTitle}
            {connectionFields}
            <div className="settings-drawer-fields">
              {connectionFieldKeys.map(renderField)}
            </div>
            {scopeFields}
          </div>

          {hasAdvanced && (
            <section hidden={!onAdvanced} aria-label="Workflow states">
              <SettingsSectionHead title="Workflow states">
                <p className="settings-drawer-field-group-help">
                  Optional — an empty one uses the default shown.
                </p>
              </SettingsSectionHead>
              <div className="settings-drawer-fields">
                {workflowFieldKeys.map(renderField)}
              </div>
            </section>
          )}

          <SettingsActions
            onSecondary={refresh}
            secondaryLabel="Revert"
            onSave={save}
            saving={saving}
            canSave={isDirty}
            primaryLabel="Save"
          />

        </>
      </SettingsPanelBody>
    </div>
  );
}

// One provider field: its name, where its value comes from, the hint, and the
// input — a secret as a password, an empty one showing the default it means.
function ProviderField({ fieldKey, field, provider, value, onChange }) {
  const label = humanizeFieldKey(fieldKey, provider);
  const isSecret = isSecretKey(fieldKey);
  const placeholder = isSecret && field.value
    ? '(set — paste again to replace)'
    : (field.default || fieldPlaceholder(fieldKey));
  return (
    <label className="settings-drawer-field">
      <span className="settings-drawer-field-label">
        <span className="settings-drawer-field-name">
          {label}
        </span>
        <span className={`settings-drawer-source source-${field.source || 'unset'}`}>
          {sourceLabel(field.source)}
        </span>
        <FieldInfoTip label={label} fieldKey={fieldKey} />
      </span>
      <input
        type={isSecret ? 'password' : 'text'}
        className="settings-drawer-input"
        value={value}
        onChange={(ev) => onChange(ev.target.value)}
        placeholder={placeholder}
        spellCheck={false}
        autoComplete="off"
        autoCapitalize="off"
        autoCorrect="off"
      />
    </label>
  );
}
