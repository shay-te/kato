import { SETTINGS_TAB_REVIEW_LOOP } from '../constants/settingsTabs.js';
import ReviewLoopModelPicker from './reviewLoop/ReviewLoopModelPicker.jsx';
import ReviewLoopRoundsPicker from './reviewLoop/ReviewLoopRoundsPicker.jsx';
import ReviewLoopStagesPicker from './reviewLoop/ReviewLoopStagesPicker.jsx';
import SchemaFieldGroup from './settings/SchemaFieldGroup.jsx';
import SettingsPanelHead from './settings/SettingsPanelHead.jsx';
import SettingsSectionHead from './settings/SettingsSectionHead.jsx';
import SettingsViewTabs, { useSettingsView } from './settings/SettingsViewTabs.jsx';

export default function ReviewLoopSettingsPanel({ highlightKey = '' }) {
  // Every schema field of this page (timeout, prompt text) is an advanced one.
  const [view, setView] = useSettingsView(highlightKey ? 'advanced' : '');
  return (
    <div className="settings-drawer-panel review-loop-settings">
      <SettingsPanelHead title="Review loop">
        <p>
          An independent reviewer checks the changes. The task agent fixes blocking issues,
          then the reviewer checks again. The review loop tag starts one automatic loop per task.
          After follow-up edits, start another loop from the task.
        </p>
      </SettingsPanelHead>
      <SettingsViewTabs active={view} onSelect={setView} />
      <div hidden={view !== 'general'}>
        <SettingsSectionHead title="Manual reviews">
          <p className="settings-drawer-field-group-help">
            These choices save immediately in this browser and match the controls on each task.
            Automatic reviews use the default model and stages, with the round limit from the tag.
          </p>
        </SettingsSectionHead>
        <div className="review-loop-pickers">
          <ReviewLoopModelPicker />
          <ReviewLoopRoundsPicker />
        </div>
        <ReviewLoopStagesPicker />
        <p className="settings-drawer-field-group-help">
          Test verification also requires <strong>Run tests</strong> in Automation.
        </p>
      </div>
      <div hidden={view !== 'advanced'}>
        <SchemaFieldGroup
          sectionId="general"
          panel={SETTINGS_TAB_REVIEW_LOOP}
          title="Manual and automatic reviews"
          description="Save to apply the timeout to the next review and your instructions to new or resumed loops. Kato adds your text to the built-in prompts. Clear a field and save to restore its default."
          highlightKey={highlightKey}
        />
      </div>
    </div>
  );
}
