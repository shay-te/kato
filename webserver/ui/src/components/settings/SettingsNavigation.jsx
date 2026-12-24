import { cx } from '../../utils/cx.js';
import { groupSettingsTabs, settingsNavIcon } from '../../utils/settingsNavGroups.js';
import SettingsIcon from './SettingsIcon.jsx';

export default function SettingsNavigation({ tabs, activeTab, onSelect }) {
  const groups = groupSettingsTabs(tabs).map(({ label, tabs: members }) => {
    const buttons = members.map(({ id, label: tabLabel, description }) => {
      const selected = activeTab === id;
      const className = cx('settings-drawer-tab', selected && 'is-active');
      const title = description || undefined;
      const icon = settingsNavIcon(id);
      const select = () => {
        onSelect(id);
      };
      return (
        <button
          key={id}
          type="button"
          role="tab"
          aria-selected={selected}
          className={className}
          onClick={select}
          data-tip-title={tabLabel}
          data-tooltip={title}
        >
          <SettingsIcon name={icon} />
          <span>{tabLabel}</span>
        </button>
      );
    });
    return (
      <div key={label} className="settings-drawer-nav-group" role="presentation">
        <div className="settings-drawer-nav-heading" role="presentation">{label}</div>
        {buttons}
      </div>
    );
  });
  return (
    <nav className="settings-drawer-tabs" role="tablist" aria-orientation="vertical">
      {groups}
    </nav>
  );
}
