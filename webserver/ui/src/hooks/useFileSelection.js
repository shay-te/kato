import { useRef, useState } from 'react';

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
    const files = Array.from(event.dataTransfer?.files || []);
    if (!files.length) { return; }
    event.preventDefault();
    onFiles(files);
  }
  const dropProps = { onDragEnter: drag, onDragOver: drag, onDragLeave: leave, onDrop: drop };
  const inputProps = { type: 'file', multiple: true, hidden: true, ref: input, onChange };
  return { pick, inputProps, dropProps, dragging };
}
