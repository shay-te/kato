import { useState } from 'react';
import { baseFileRawUrl, fileRawUrl } from '../api.js';

function Side({ label, src, alt, tone }) {
  const [failed, setFailed] = useState(false);
  const picture = failed
    ? <p className="image-diff-missing">This image could not be loaded.</p>
    : <img className="editor-pane-asset-image" src={src} alt={alt} onError={() => setFailed(true)} />;
  return (
    <figure className={`image-diff-side is-${tone}`}>
      <figcaption>{label}</figcaption>
      {picture}
    </figure>
  );
}

// A changed picture: what it was, and what it is now. An added one has no
// "before", a deleted one no "after".
export default function ImageDiff({ file, repoId, repoCwd, taskId }) {
  const sides = [];
  if (file.type !== 'add') {
    const src = baseFileRawUrl(taskId, repoId, file.oldPath, file.oldRevision);
    const label = file.type === 'delete' ? 'Deleted' : 'Before';
    sides.push({ label, src, alt: `${label}: ${file.oldPath}`, tone: 'before' });
  }
  if (file.type !== 'delete') {
    const cwd = String(repoCwd || '').replace(/\/+$/, '');
    const src = fileRawUrl(taskId, `${cwd}/${file.newPath}`, file.newRevision);
    const label = file.type === 'add' ? 'Added' : 'After';
    sides.push({ label, src, alt: `${label}: ${file.newPath}`, tone: 'after' });
  }
  return (
    <div className="image-diff">
      {sides.map((side) => <Side key={side.src} {...side} />)}
    </div>
  );
}
