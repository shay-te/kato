import { useFileSelection } from '../../hooks/useFileSelection.js';
import { toast } from '../../stores/toastStore.js';
import { humanSize } from '../../utils/textAttachment.js';
import { addAttachments, removeAttachmentAt } from './newTaskHelpers.js';

// Adds ``picked`` to the draft's files, warning about any over the size cap.
// Shared by this section's picker / drop and the pane's own paste / drop.
export function attachFiles(files, picked, onChange) {
  const { files: next, rejected } = addAttachments(files, picked);
  onChange(next);
  if (rejected.length > 0) {
    toast.show({
      kind: 'warning',
      title: 'Some files were too large',
      message: `${rejected.join(', ')} — max 64 MB per file.`,
      durationMs: 6000,
    });
  }
  return next.length - (files || []).length;
}

// Documents handed over while drafting — a spec, a CSV, a PDF. Creating the
// task IS its first prompt (the opener runs as soon as the clone is ready),
// so this is the one chance to attach them before the agent's first turn,
// not something patched in later over chat. Presentational only: ``files``
// and its persistence live in NewTaskPane, same split as NewTaskRepositories.
export default function NewTaskAttachments({ files, onChange }) {
  const { pick, inputProps, dropProps, dragging } = useFileSelection(ingest);

  function ingest(picked) {
    attachFiles(files, picked, onChange);
  }

  return (
    <section
      className={`new-task-section new-task-attachments${dragging ? ' is-drop-target' : ''}`}
      {...dropProps}
    >
      <h4 className="new-task-section-title">
        Attachments
        <span className="new-task-repos-count">{files.length ? `${files.length} file(s)` : ''}</span>
      </h4>
      {files.length > 0 && (
        <ul className="new-task-attachments-list">
          {files.map((file, index) => (
            <li key={`${file.name}-${file.size}-${index}`} className="new-task-attachment">
              <span className="new-task-attachment-name" data-tooltip={file.name}>{file.name}</span>
              <span className="new-task-attachment-size">{humanSize(file.size)}</span>
              <button
                type="button"
                className="new-task-attachment-remove"
                aria-label={`Remove ${file.name}`}
                data-tooltip="Remove"
                onClick={() => onChange(removeAttachmentAt(files, index))}
              >
                ×
              </button>
            </li>
          ))}
        </ul>
      )}
      <button
        type="button"
        id="new-task-attach"
        className="new-task-attach-btn"
        onClick={pick}
      >
        <span aria-hidden="true">+</span> Attach files…
      </button>
      <input {...inputProps} aria-label="Attach files" />
      <p className="new-task-attachments-hint">
        Documents and images the agent should read from the start — a spec, a CSV, a PDF, a
        screenshot. Drop them anywhere on this page, paste them into the description, or click to pick.
      </p>
    </section>
  );
}
