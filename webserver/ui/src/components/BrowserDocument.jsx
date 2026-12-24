import { useEffect, useState } from 'react';
import { humanSize } from '../utils/textAttachment.js';
import { readBrowserDocument } from './browserDocument.js';
import MarkdownContent, { FencedCodeBlock } from './MarkdownContent.jsx';
import Icon from './Icon.jsx';

function MediaPreview({ document, name }) {
  const blob = document.pdf || document.image;
  const [url, setUrl] = useState('');
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const source = URL.createObjectURL(blob);
    setUrl(source);
    return () => { URL.revokeObjectURL(source); };
  }, [blob]);
  if (!url) { return null; }
  if (document.pdf) {
    return (
      <object type="application/pdf" data={url} aria-label={name} className="browser-pdf">
        <div className="browser-empty">
          <span>PDF preview is unavailable in this browser.</span>
          <a href={url} download={name}>Save a copy</a>
        </div>
      </object>
    );
  }
  if (failed) { return <div className="browser-empty" role="alert">This image could not be displayed.</div>; }
  return (
    <div className="editor-pane-asset">
      <img className="editor-pane-asset-image" src={url} alt={name} onError={() => setFailed(true)} />
    </div>
  );
}

function DocumentBody({ document, name, source }) {
  if (!document) { return <div className="browser-empty" role="status">Opening file…</div>; }
  if (document.error) { return <div className="browser-empty" role="alert">{document.error}</div>; }
  if (document.pdf || document.image) { return <MediaPreview document={document} name={name} />; }
  if (document.html) {
    return <FencedCodeBlock language="html" text={document.text} preview />;
  }
  if (document.markdown && !source) {
    return (
      <div className="editor-pane-markdown">
        <MarkdownContent local>{document.text}</MarkdownContent>
      </div>
    );
  }
  const notice = document.notice && <div className="browser-error" role="status">{document.notice}</div>;
  return (
    <>
      {notice}
      <pre className="browser-text">{document.text}</pre>
    </>
  );
}

export default function BrowserDocument({ file, active }) {
  const [document, setDocument] = useState(null);
  const [source, setSource] = useState(false);
  useEffect(() => {
    let closed = false;
    readBrowserDocument(file).then((result) => {
      if (!closed) { setDocument(result); }
    });
    return () => { closed = true; };
  }, [file]);
  const size = humanSize(file.size);
  const label = source ? 'Preview' : 'Source';
  const toggle = document?.markdown && (
    <button type="button" aria-pressed={source} onClick={() => setSource(!source)}>{label}</button>
  );
  return (
    <section className="browser-page browser-document" aria-label={file.name} hidden={!active}>
      <header className="chat-preview-actions">
        <Icon name="file" />
        <span className="file-tab-label" data-tooltip={file.name}>{file.name}</span>
        <span>{size}</span>
        {toggle}
      </header>
      <DocumentBody document={document} name={file.name} source={source} />
    </section>
  );
}
