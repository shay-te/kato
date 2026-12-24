import { fieldInfo } from '../../utils/fieldHelp.js';

export default function FieldInfoTip({ label, fieldKey, text, extra }) {
  const help = text ?? fieldInfo(fieldKey, extra);
  const description = help || label;
  return (
    <span
      className="settings-drawer-field-info tooltip-above"
      tabIndex={0}
      role="img"
      aria-label="Field info"
      data-tooltip={description}
      data-tip-title={label}
      data-tip-label="Variable"
      data-tip-value={fieldKey}
    >
      ⓘ
    </span>
  );
}
