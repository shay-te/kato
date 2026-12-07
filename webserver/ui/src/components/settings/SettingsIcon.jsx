import Icon from '../Icon.jsx';
import azureIcon from '../../assets/settings-azure.svg';
import bedrockIcon from '../../assets/settings-bedrock.svg';
import bitbucketIcon from '../../assets/settings-bitbucket.svg';
import claudeIcon from '../../assets/settings-claude.png';
import githubIcon from '../../assets/settings-github.svg';
import gitlabIcon from '../../assets/settings-gitlab.svg';
import gptIcon from '../../assets/settings-gpt.png';
import grokIcon from '../../assets/settings-grok.png';
import jiraIcon from '../../assets/settings-jira.svg';
import openCodeIcon from '../../assets/settings-opencode.svg';
import openHandsIcon from '../../assets/settings-openhands.svg';
import openRouterIcon from '../../assets/settings-openrouter.png';
import youtrackIcon from '../../assets/settings-youtrack.png';

const brandIcons = new Map([
  ['azure', azureIcon],
  ['bedrock', bedrockIcon],
  ['bitbucket', bitbucketIcon],
  ['claude', claudeIcon],
  ['github', githubIcon],
  ['gitlab', gitlabIcon],
  ['gpt', gptIcon],
  ['grok', grokIcon],
  ['jira', jiraIcon],
  ['opencode', openCodeIcon],
  ['openhands', openHandsIcon],
  ['openrouter', openRouterIcon],
  ['youtrack', youtrackIcon],
]);

export default function SettingsIcon({ name }) {
  const src = brandIcons.get(name);
  if (src) {
    return <img className="settings-menu-icon" data-icon={name} src={src} alt="" aria-hidden="true" />;
  }
  return <Icon name={name} className="settings-menu-icon" />;
}
