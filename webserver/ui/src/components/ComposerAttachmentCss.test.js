// An attached image has to be recognisable in the composer.
//
// The operator's report was "attaching an image shows just a white square".
// The data URL was provably correct, so the fault was presentation: the 56px
// tile used ``object-fit: cover``, which scales the image to FILL the tile and
// crops the overflow. On a wide screenshot that leaves a centre sliver — often
// an empty region — which reads as a blank square rather than as a crop.
//
// ``contain`` shows the whole frame instead. Guarded here because nothing in
// the JSX tests can see a computed style, so a revert to ``cover`` would pass
// every other gate silently.

import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const css = readFileSync(
  join(new URL('..', import.meta.url).pathname, '../../static/css/app.css'),
  'utf8',
);

// The selector may lead a rule it shares with others (a selector list): the
// chat prompt's thumbnails share the tile's look.
function ruleBody(selector) {
  let start = css.indexOf(`\n${selector} {`);
  if (start === -1) { start = css.indexOf(`\n${selector},\n`); }
  assert.notEqual(start, -1, `no rule for ${selector}`);
  return css.slice(start, css.indexOf('}', start));
}

test('the thumbnail shows the whole image, not a centre crop', () => {
  const body = ruleBody('.message-attachment img');
  assert.match(body, /object-fit:\s*contain;/);
  assert.doesNotMatch(
    body,
    /object-fit:\s*cover;/,
    'cover crops a wide screenshot to a sliver — that is the "white square" bug.',
  );
});

test('the tile is big enough to be worth looking at', () => {
  // 56px was too small to identify a screenshot by.
  const body = ruleBody('.message-attachment');
  const width = /width:\s*(\d+)px;/.exec(body);
  assert.ok(width, 'no explicit width on the attachment tile');
  assert.ok(
    Number(width[1]) >= 72,
    `attachment tile is ${width[1]}px — too small to recognise an image in.`,
  );
});

test('the thumbnail advertises that it opens', () => {
  // The affordance IS the fix for "I cannot see what I attached".
  assert.match(ruleBody('.message-attachment-open'), /cursor:\s*zoom-in;/);
});

test('the full preview scales down instead of overflowing the modal', () => {
  const body = ruleBody('.image-preview-full');
  assert.match(body, /max-width:\s*100%;/);
  // Bounded by the window (less the modal's header), whatever the unit math.
  assert.match(body, /max-height:\s*(\d+vh|calc\(\d+vh - \d+px\));/);
});


test('a chat prompt\'s thumbnails show the whole image too, and open larger', () => {
  // "allow me to see small preview of the images and click to make them larger"
  assert.match(ruleBody('.chat-prompt-image img'), /object-fit:\s*contain;/);
  assert.match(css, /\n\.chat-prompt-image \{[^}]*cursor:\s*zoom-in;/);
  // Above the collapsed prompt's fade, so never dimmed by it.
  assert.match(ruleBody('.chat-prompt-images'), /z-index:\s*1;/);
});

test('the full-size view really is big: the shared 720px modal box does not win', () => {
  // ``.image-preview-modal`` alone lost to the later ``.adopt-session-modal``
  // rule (same specificity), so "full size" was 718px wide on any screen.
  assert.match(ruleBody('.adopt-session-modal.image-preview-modal'), /width:\s*min\(1600px, 94vw\);/);
  assert.match(ruleBody('.image-preview-full'), /object-fit:\s*contain;/);
});
