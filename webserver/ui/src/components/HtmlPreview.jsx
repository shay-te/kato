import { useState } from 'react';
import { hasInlineScript, previewDocument } from './htmlPreview.js';

export default function HtmlPreview({ text, children, copyButton }) {
  const [source, setSource] = useState(false);
  const [running, setRunning] = useState(false);
  const sandbox = running ? 'allow-scripts' : '';
  const documentText = previewDocument(text, running);
  const frame = source ? children : (
    <iframe
      key={sandbox}
      className="chat-preview-frame"
      title="HTML preview"
      sandbox={sandbox}
      referrerPolicy="no-referrer"
      loading="lazy"
      srcDoc={documentText}
    />
  );
  function toggleSource() {
    setRunning(false);
    setSource(!source);
  }
  const label = source ? 'Preview' : 'Source';
  const runLabel = running ? 'Stop JavaScript' : 'Run JavaScript';
  const runDisabled = !hasInlineScript(text);
  const hint = runDisabled
    ? 'Run JavaScript is unavailable because this preview contains no inline scripts.'
    : 'Run embedded JavaScript in this preview only. Review the source first.';
  function toggleScripts() {
    setSource(false);
    setRunning(!running);
  }
  return (
    <div className="md-code-block">
      <div className="chat-preview-actions">
        <button type="button" onClick={toggleSource}>{label}</button>
        <button type="button" onClick={toggleScripts} disabled={runDisabled}
          aria-pressed={running} data-tooltip={hint}>{runLabel}</button>
        {copyButton}
      </div>
      {frame}
    </div>
  );
}
