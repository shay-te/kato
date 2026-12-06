import Icon from '../Icon.jsx';
import bedrockIcon from '../../assets/settings-bedrock.svg';
import claudeIcon from '../../assets/settings-claude.png';
import gptIcon from '../../assets/settings-gpt.png';
import grokIcon from '../../assets/settings-grok.png';
import openCodeIcon from '../../assets/settings-opencode.svg';
import openHandsIcon from '../../assets/settings-openhands.svg';
import openRouterIcon from '../../assets/settings-openrouter.png';

const brandIcons = new Map([
  ['bedrock', bedrockIcon],
  ['claude', claudeIcon],
  ['gpt', gptIcon],
  ['grok', grokIcon],
  ['opencode', openCodeIcon],
  ['openhands', openHandsIcon],
  ['openrouter', openRouterIcon],
]);

export default function SettingsIcon({ name }) {
  const src = brandIcons.get(name);
  if (src) {
    return <img className="settings-menu-icon" data-icon={name} src={src} alt="" aria-hidden="true" />;
  }
  return <Icon name={name} className="settings-menu-icon" />;
}
