import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import Icon from './Icon.jsx';
import HtmlPreview from './HtmlPreview.jsx';
import { isVisualFence } from './htmlPreview.js';
import { useCopyAction } from '../hooks/useCopyAction.js';

// Renders Claude assistant text as GitHub-flavored markdown.
// Fenced ``` blocks get a copy button; everything else (headings,
// lists, tables, links, inline code, etc.) falls through to the
// default react-markdown renderers.

export default function MarkdownContent({ children, chat = false, local = false }) {
  const components = local ? LOCAL_COMPONENTS : chat ? CHAT_COMPONENTS : MARKDOWN_COMPONENTS;
  const source = typeof children === 'string'
    ? children
    : String(children ?? '');
  return (
    <ReactMarkdown
      remarkPlugins={[remarkGfm]}
      components={components}
    >
      {source}
    </ReactMarkdown>
  );
}

// react-markdown v9 dropped the ``inline`` prop on ``code``, so we
// override ``pre`` to catch fenced blocks (which always render as
// <pre><code>…</code></pre>) and let ``code`` handle the inline
// variant on its own.
function InlineCode({ children }) {
  return <code className="md-inline-code">{children}</code>;
}

function ChatPreBlock({ children }) {
  return <PreBlock chat>{children}</PreBlock>;
}

function PreBlock({ children, chat = false }) {
  const child = Array.isArray(children) ? children[0] : children;
  const childClassName = child?.props?.className || '';
  const langMatch = /language-([\w-]+)/.exec(childClassName);
  const language = langMatch ? langMatch[1] : '';
  const text = childrenToText(child?.props?.children);
  const preview = chat && isVisualFence(language);
  return <FencedCodeBlock language={language} text={text} preview={preview} />;
}

export function FencedCodeBlock({ language, text, preview }) {
  const { copied, copy } = useCopyAction();
  const className = `md-code-block-code language-${language || 'plain'}`;
  const label = language || 'code';
  const copyLabel = copied ? 'Copied' : 'Copy code';
  const tooltip = copied ? 'Copied!' : copyLabel;
  const icon = copied ? 'check' : 'copy';
  const copyButton = (
    <button type="button" className="md-code-block-copy"
      onClick={(e) => { copy(text, e); }} aria-label={copyLabel} data-tooltip={tooltip}>
      <Icon name={icon} />
    </button>
  );
  const code = (
    <pre className="md-code-block-pre">
      <code className={className}>{text}</code>
    </pre>
  );
  if (preview) {
    return <HtmlPreview key={text} text={text} copyButton={copyButton}>{code}</HtmlPreview>;
  }
  return (
    <div className="md-code-block">
      <div className="md-code-block-header">
        <span className="md-code-block-lang">{label}</span>
        {copyButton}
      </div>
      {code}
    </div>
  );
}

function childrenToText(children) {
  if (children == null) { return ''; }
  if (typeof children === 'string') { return children; }
  if (Array.isArray(children)) {
    return children.map(childrenToText).join('');
  }
  if (typeof children === 'object' && children.props) {
    return childrenToText(children.props.children);
  }
  return String(children);
}

// Open links in a new tab — operators jumping out of the chat to a
// docs page shouldn't lose their planning-UI tab.
function MarkdownLink({ href, children }) {
  return (
    <a href={href} target="_blank" rel="noopener noreferrer">
      {children}
    </a>
  );
}

const MARKDOWN_COMPONENTS = {
  pre: PreBlock,
  code: InlineCode,
  a: MarkdownLink,
};
const CHAT_COMPONENTS = { ...MARKDOWN_COMPONENTS, pre: ChatPreBlock };

// Opening a local document must not fetch image URLs embedded in the file.
function LocalImage({ alt }) {
  const label = alt || 'Image';
  return <span>{label}</span>;
}

const LOCAL_COMPONENTS = { ...CHAT_COMPONENTS, img: LocalImage };
