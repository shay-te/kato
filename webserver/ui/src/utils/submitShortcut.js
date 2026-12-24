// Keep Enter available for newlines and for confirming text composition.
export function submitOnShortcut(event, submit) {
  if (event.key !== 'Enter' || !(event.metaKey || event.ctrlKey)
    || event.shiftKey || event.altKey || event.nativeEvent.isComposing || event.defaultPrevented) {
    return;
  }
  event.preventDefault();
  if (!event.repeat) { submit(); }
}
