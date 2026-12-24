const richCards = new WeakMap();
const HOVER_DELAY_MS = 350;
const CROSS_GAP_MS = 180;
const SCROLLABLE_CARD = '.tab-tooltip.is-scrollable';

function inCard(target) {
  return target instanceof Element && target.closest(SCROLLABLE_CARD);
}

export function registerHoverCard(node, show) {
  richCards.set(node, show);
  return () => { richCards.delete(node); };
}

// The diff viewer and Monaco create their own gutter nodes outside our JSX.
function gutterHelp(node) {
  if (node.matches('.diff-file .diff-gutter')) {
    return 'Add an inline comment on this line. Right-click for file actions.';
  }
  if (node.matches('.monaco-editor .kato-add-comment-glyph')) { return 'Add comment on this line'; }
  return '';
}

function triggerFor(target, active) {
  for (let node = target; node instanceof Element; node = node.parentElement) {
    if (node.matches('iframe')) { return null; }
    if (node === active || richCards.has(node) || node.dataset.tooltip || node.getAttribute('title') || gutterHelp(node)) { return node; }
  }
  return null;
}

// One active trigger across the app, including portals and disabled buttons.
export function watchTooltips(showText) {
  let anchor = null;
  let title = null;
  let timer;
  let leaving;
  let visible = null;
  const observer = new MutationObserver((changes) => {
    if (!anchor?.isConnected || changes.some((change) => change.type === 'attributes')) { refresh(); }
  });

  function dismiss(event) {
    if (inCard(event?.target)) { return; }
    clearTimeout(timer);
    visible?.(null);
    visible = null;
  }

  function leave() {
    clearTimeout(leaving);
    leaving = null;
    dismiss();
    observer.disconnect();
    if (anchor?.getAttribute('title') === '') {
      if (title === null) { anchor.removeAttribute('title'); }
      else if (title) { anchor.setAttribute('title', title); }
    }
    title = null;
    anchor = null;
  }

  function refresh(initial = false) {
    if (!anchor?.isConnected) { leave(); return; }
    // Suppress the native bubble only while this trigger is active. Keep
    // React's most recent title if the text changes during the hover.
    const current = anchor.getAttribute('title');
    if (initial || current !== '') { title = current; }
    const inherited = current === null && anchor.parentElement?.closest('[title]');
    if (current || inherited) { anchor.setAttribute('title', ''); }
    if (!visible) { return; }
    const text = anchor.dataset.tooltip || title || gutterHelp(anchor);
    if (visible === showText && !text) { dismiss(); return; }
    visible({ node: anchor, text });
  }

  function enter(event) {
    if (event.pointerType === 'touch' || event.sourceCapabilities?.firesTouchEvents) { return; }
    const next = inCard(event.target) ? anchor : triggerFor(event.target, anchor);
    if (next === anchor) {
      clearTimeout(leaving);
      leaving = null;
      return;
    }
    if (leaving) {
      clearTimeout(leaving);
      leaving = setTimeout(() => activate(next), CROSS_GAP_MS);
      return;
    }
    activate(next);
  }

  function activate(next) {
    leave();
    if (!next?.isConnected) { return; }
    anchor = next;
    refresh(true);
    observer.observe(anchor, {
      attributeFilter: ['title', 'data-tooltip', 'aria-label', 'data-tip-title', 'data-tip-label', 'data-tip-value', 'disabled', 'aria-disabled'],
    });
    // A removed trigger gets no mouseout. Watch only its ancestor chain.
    for (let parent = anchor.parentElement; parent; parent = parent.parentElement) {
      observer.observe(parent, { childList: true });
    }
    timer = setTimeout(() => {
      visible = richCards.get(anchor) || showText;
      refresh();
    }, HOVER_DELAY_MS);
  }

  function exit(event) {
    if (!anchor || inCard(event.relatedTarget)) { return; }
    if (event.relatedTarget instanceof Node && anchor.contains(event.relatedTarget)) { return; }
    // Let the pointer cross the gap to scroll a tall card.
    if (visible && event.relatedTarget && document.querySelector(SCROLLABLE_CARD)) {
      clearTimeout(leaving);
      leaving = setTimeout(leave, CROSS_GAP_MS);
      return;
    }
    leave();
  }

  function keydown(event) {
    if (event.key === 'Escape') { dismiss(); }
  }

  const events = {
    pointerover: enter, pointerout: exit, mouseover: enter, mouseout: exit, focusin: enter, focusout: exit,
    pointerdown: dismiss, click: dismiss, dragstart: dismiss, input: dismiss, keydown,
    scroll: dismiss, resize: dismiss,
  };
  for (const [type, handler] of Object.entries(events)) {
    window.addEventListener(type, handler, true);
  }
  window.addEventListener('blur', leave);
  return () => {
    leave();
    for (const [type, handler] of Object.entries(events)) {
      window.removeEventListener(type, handler, true);
    }
    window.removeEventListener('blur', leave);
  };
}
