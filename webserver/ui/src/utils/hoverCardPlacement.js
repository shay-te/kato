const GAP = 8;
const VIEWPORT_PAD = 8;

function clamp(start, size, viewport) {
  return Math.max(VIEWPORT_PAD, Math.min(start, viewport - size - VIEWPORT_PAD));
}

// Flip when the preferred side is too small, then clamp both axes.
export function placeHoverCard(anchor, card, viewport, placement = 'beside', align = 'start') {
  const room = Math.max(anchor.left, viewport.width - anchor.right);
  const beside = placement === 'beside' && room >= card.width + GAP + VIEWPORT_PAD;
  const start = beside ? anchor.left : anchor.top;
  const end = beside ? anchor.right : anchor.bottom;
  const size = beside ? card.width : card.height;
  const limit = beside ? viewport.width : viewport.height;
  const after = limit - end;
  const before = placement === 'above'
    ? start >= size + GAP + VIEWPORT_PAD || start >= after
    : after < size + GAP + VIEWPORT_PAD && start > after;
  const available = beside ? viewport.height - 2 * VIEWPORT_PAD : Math.max(start, after) - GAP - VIEWPORT_PAD;
  // A large preview surface can fill the viewport. Keep its help readable.
  const height = Math.min(card.height, Math.max(available, viewport.height / 3));
  const scroll = height < card.height ? { maxHeight: height } : {};
  const length = beside ? size : height;
  const at = clamp(before ? start - GAP - length : end + GAP, length, limit);
  if (beside) {
    return { top: clamp(anchor.top, height, viewport.height), left: at, placement: before ? 'left' : 'right', ...scroll };
  }
  const offset = anchor.right - anchor.left - card.width;
  const left = anchor.left + (align === 'end' ? offset : align === 'center' ? offset / 2 : 0);
  return { top: at, left: clamp(left, card.width, viewport.width), placement: before ? 'above' : 'below', ...scroll };
}
