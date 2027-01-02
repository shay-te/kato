// The General / Advanced switch at the top of a settings page that has both
// (Action Guard uses it for Rules / Activity log). Which view is on is the
// page's own state, from ``useSettingsView``.
import { useEffect, useState } from 'react';

export const ADVANCED_VIEWS = Object.freeze([
  Object.freeze({ id: 'general', label: 'General' }),
  Object.freeze({ id: 'advanced', label: 'Advanced' }),
]);

// ``wanted`` is a view something else asks for (a settings search hit): it is
// switched to whenever it changes, and the operator can switch away again.
export function useSettingsView(wanted = '', views = ADVANCED_VIEWS) {
  const [view, setView] = useState(wanted || views[0].id);
  useEffect(() => {
    if (wanted) { setView(wanted); }
  }, [wanted]);
  return [view, setView];
}

export default function SettingsViewTabs({ active, onSelect, views = ADVANCED_VIEWS }) {
  const buttons = views.map((view) => (
    <button
      key={view.id}
      type="button"
      role="tab"
      aria-selected={active === view.id}
      className={`settings-view-tab${active === view.id ? ' is-active' : ''}`}
      onClick={() => onSelect(view.id)}
    >
      {view.label}
    </button>
  ));
  return <div className="settings-view-tabs" role="tablist">{buttons}</div>;
}
