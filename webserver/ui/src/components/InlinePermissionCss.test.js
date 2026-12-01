// The inline permission ask is PART OF THE CHAT, and stays answerable.
//
// It used to be absolutely positioned over the chat, above the floating
// composer, with its own scroll cap. That covered the replies the question
// was about, and the wheel stopped at the card, so the operator could not
// scroll up to read what the agent had said before asking ("make it part of
// the chat, let me scroll to the top"). It is now an entry in the
// transcript's normal flow; ``#event-log`` already reserves room for the
// floating composer at its bottom, so the last entry clears it.
//
// Asserted against the COMPILED css, because that is what the browser
// actually received:
//   1. the card is in the transcript's flow, not floating over it,
//   2. it has no scroller of its own (the chat is the one scroller),
//   3. the decision row stays reachable (sticky to the chat's bottom),
//   4. an empty slot costs the log nothing.

import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const css = readFileSync(
  new URL('../../../static/css/app.css', import.meta.url),
  'utf8',
);

function ruleBody(selector) {
  const at = css.indexOf(selector);
  assert.ok(at !== -1, `no rule emitted for ${selector}`);
  const open = css.indexOf('{', at);
  const close = css.indexOf('}', open);
  // Declarations only: the comments explain what used to be here, and
  // naming an old property must not read as setting it.
  return css.slice(open + 1, close).replace(/\/\*[\s\S]*?\*\//g, '');
}

test('the card is in the transcript\'s flow, not floating over it', () => {
  const body = ruleBody('.modal.is-inline {');
  assert.doesNotMatch(body, /position:\s*(absolute|fixed)/);
  assert.match(body, /position:\s*static/);
  // No offset against the composer: the log's own padding clears it.
  assert.doesNotMatch(body, /bottom:/);
  assert.doesNotMatch(body, /transform:/);
});

test('the log still reserves room for the floating composer', () => {
  // What keeps the last entry (this card) clear of the input now.
  assert.match(css, /padding-bottom:\s*calc\(var\(--composer-h/);
});

test('the card has no scroller of its own', () => {
  // A card with its own cap + overflow swallowed the wheel, so scrolling up
  // to read the chat stopped dead at it. The base .modal-card caps at 80vh
  // and clips; the inline card must undo both.
  const body = ruleBody('.modal.is-inline .modal-card {');
  assert.match(body, /max-height:\s*none/);
  assert.match(body, /overflow:\s*visible/);
  assert.doesNotMatch(body, /overflow-y:\s*auto/);
  assert.doesNotMatch(body, /overscroll-behavior/);
});

test('the decision row stays reachable while the card is on screen', () => {
  // Sticky to the chat's scrollport, whose content box ends above the
  // composer — so a tall ask's buttons park just above the input.
  const body = ruleBody('.modal.is-inline .modal-actions {');
  assert.match(body, /position:\s*sticky/);
  assert.match(body, /bottom:\s*0/);
  // Opaque, or the scrolling content shows through the buttons.
  assert.match(body, /background:\s*#/);
});

test('an empty slot costs the log nothing', () => {
  // display: contents — the card is a flex item of the log like a bubble,
  // and an empty slot adds no row gap.
  const body = ruleBody('#chat-permission-slot {');
  assert.match(body, /display:\s*contents/);
});
