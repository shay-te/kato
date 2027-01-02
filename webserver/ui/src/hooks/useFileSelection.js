import { useRef, useState } from 'react';
import { toast } from '../stores/toastStore.js';
import { clipboardFiles } from '../utils/imageAttachment.js';

// A picker and a drop target collect the same local Files. The caller decides
// whether to preview them, attach them to a message or keep them in a draft.
export function useFileSelection(onFiles, disabled = false) {
  const input = useRef(null);
  const [dragging, setDragging] = useState(false);

  function pick() { input.current?.click(); }
  function onChange(event) {
    const files = Array.from(event.target.files || []);
    event.target.value = '';
    if (!disabled && files.length) { onFiles(files); }
  }
  function drag(event) {
    if (disabled || !Array.from(event.dataTransfer?.types || []).includes('Files')) { return; }
    event.preventDefault();
    setDragging(true);
  }
  function leave(event) {
    if (!event.currentTarget.contains(event.relatedTarget)) { setDragging(false); }
  }
  function drop(event) {
    setDragging(false);
    if (disabled || event.defaultPrevented) { return; }
    if (!Array.from(event.dataTransfer?.types || []).includes('Files')) { return; }
    event.preventDefault();
    const files = clipboardFiles(event.dataTransfer);
    // Some apps drag a picture without handing over its file. The box lit up,
    // so say why nothing was added.
    if (!files.length) {
      toast.show({
        kind: 'warning',
        title: 'Nothing was added',
        message: 'The drag carried no file. Save the picture first and drop that file, or copy it and paste here.',
        durationMs: 8000,
      });
      return;
    }
    onFiles(files);
  }
  const dropProps = { onDragEnter: drag, onDragOver: drag, onDragLeave: leave, onDrop: drop };
  const inputProps = { type: 'file', multiple: true, hidden: true, ref: input, onChange };
  return { pick, inputProps, dropProps, dragging };
}
