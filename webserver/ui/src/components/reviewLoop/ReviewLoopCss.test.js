// The loop's marks must never move anything the operator is reading.
//
// A loop starts and ends while someone is mid-task. If the tab mark or the
// header dot took up width, the whole tab strip / header row would re-flow at
// that moment. They are laid OVER their host instead — checked against the
// compiled stylesheet, since jsdom has no layout to measure.

import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const css = readFileSync(
  join(new URL('..', import.meta.url).pathname, '../../../static/css/app.css'),
  'utf8',
);

// Every rule for exactly ``selector``, joined: a selector may be declared in
// more than one place, and the property under test can live in any of them.
function ruleBody(selector) {
  const bodies = [];
  let start = css.indexOf(`\n${selector} {`);
  while (start !== -1) {
    bodies.push(css.slice(start, css.indexOf('}', start)));
    start = css.indexOf(`\n${selector} {`, start + 1);
  }
  assert.notEqual(bodies.length, 0, `no rule for ${selector}`);
  return bodies.join('\n');
}

test('the header dot is laid over its button, which keeps its own size', () => {
  assert.match(ruleBody('.review-loop-dot'), /position:\s*absolute;/);
  assert.match(ruleBody('.review-loop-dot'), /pointer-events:\s*none;/);
  assert.match(ruleBody('.review-loop-button'), /position:\s*relative;/);
});

test('the row\'s loop and plan marks sit in the row: never absolute, never shrunk', () => {
  // One rule for both marks (the loop's selector leads the list).
  assert.match(css, /\n\.tabs-pane-side \.tab \.tab-review-loop-badge,\n\.tabs-pane-side \.tab \.tab-plan-queue-badge \{/);
  const mark = ruleBody('.tabs-pane-side .tab .tab-plan-queue-badge');
  assert.doesNotMatch(mark, /position:\s*absolute;/);
  assert.match(mark, /flex-shrink:\s*0;/);
  assert.match(ruleBody('.tabs-pane-side .tab .tab-plan-queue-badge.is-good'), /color:/);
});

test('the chip gives way inside the title area instead of pushing the actions', () => {
  assert.match(ruleBody('.review-loop-chip'), /flex-shrink:\s*0;/);
  assert.match(ruleBody('.review-loop-chip'), /white-space:\s*nowrap;/);
});

test('the pane\'s controls hold the trailing edge, running or not', () => {
  // Stop while a loop runs; the round limit + Start / Run again otherwise —
  // one group, pushed right, so the controls never trade places.
  assert.match(ruleBody('.review-loop-pane-actions'), /margin-left:\s*auto;/);
  assert.match(ruleBody('.review-loop-pane-actions'), /flex-shrink:\s*0;/);
});

test('the pane header: the title keeps its words, the status gives way', () => {
  assert.match(ruleBody('.review-loop-pane-title'), /flex-shrink:\s*0;/);
  assert.match(ruleBody('.review-loop-pane-title'), /white-space:\s*nowrap;/);
  assert.doesNotMatch(ruleBody('.review-loop-pane-title'), /flex:\s*1;/);
  assert.match(ruleBody('.review-loop-pane-status'), /flex:\s*1 1 auto;/);
  assert.match(ruleBody('.review-loop-pane-status'), /text-overflow:\s*ellipsis;/);
});

test('"Up to [N rounds]" reads on one line', () => {
  // It once shared its class with the list of rounds (a column) and stacked.
  const picker = ruleBody('.review-loop-round-limit');
  assert.match(picker, /display:\s*inline-flex;/);
  assert.doesNotMatch(picker, /flex-direction:\s*column;/);
});


test('a running loop rings the whole task pill (overlay ::after, own axis)', () => {
  const ring = ruleBody('.tabs-pane-side .tab.has-review-loop::after');
  assert.match(ring, /position:\s*absolute;/);
  assert.match(ring, /border:\s*1\.5px solid/);
  assert.match(ring, /pointer-events:\s*none;/);
  // Overlaid, so it layers over the active/attention backgrounds without
  // touching the status dot's own box-shadow.
  assert.match(ring, /inset:\s*-2px;/);
});

test('the loop ring follows the row\'s corners (row radius + the 2px outset)', () => {
  // It stayed a 999px pill after the rows became rounded boxes and bulged
  // out at both ends of the row.
  const px = (body) => Number(/border-radius:\s*([\d.]+)px;/.exec(body)?.[1]);
  const row = px(ruleBody('.tabs-pane-side .tab'));
  const ring = px(ruleBody('.tabs-pane-side .tab.has-review-loop::after'));
  assert.ok(row > 0, 'the row states a px radius');
  assert.equal(ring, row + 2);
});

test('a loop tab in the shared strip reads as its own kind', () => {
  // Indigo active underline (not the files' cyan), and the loop glyph tinted
  // by the loop's state.
  assert.match(ruleBody('.file-tab.is-review-loop.active'), /border-bottom-color:\s*#a78bfa;/);
  assert.match(ruleBody('.file-tab-loop-icon.is-running'), /color:\s*#a78bfa;/);
  assert.match(ruleBody('.file-tab-loop-icon.is-good'), /color:/);
});

test('a round\'s duration sits beside its outcome, muted, in even digits', () => {
  const body = ruleBody('.review-loop-round-duration');
  assert.match(body, /font-variant-numeric: tabular-nums/);
  assert.match(body, /color:/);
});

test('the reviewing dot is the loop\'s indigo, pulsing — steady for reduced motion', () => {
  const body = ruleBody('.status-reviewing');
  assert.match(body, /background: #a78bfa/);
  assert.match(body, /animation: review-loop-pulse/);
  assert.match(css, /@media \(prefers-reduced-motion: reduce\) \{\s*\.status-reviewing \{\s*animation: none;/);
  assert.match(ruleBody('.tab-tooltip-dot.status-reviewing'), /background: #a78bfa/);
});

// UNA-3454: the header's summary is one line cut with "…"; the name, the clock
// and the outcome never shrink, so a long end reason cannot run over them.
test('the round header keeps its summary to one line and never squeezes the clock', () => {
  const counts = ruleBody('.review-loop-round-counts');
  for (const [property, value] of [['overflow', 'hidden'], ['text-overflow', 'ellipsis'], ['white-space', 'nowrap']]) {
    assert.match(counts, new RegExp(`${property}\\s*:\\s*${value}\\s*;`));
  }
  for (const selector of ['.review-loop-round-name', '.review-loop-round-duration']) {
    const body = ruleBody(selector);
    assert.match(body, /flex-shrink\s*:\s*0\s*;/, `${selector} must not shrink`);
    assert.match(body, /white-space\s*:\s*nowrap\s*;/, `${selector} must not wrap`);
  }
  // The outcome is a word or two of any length: it gives way with an ellipsis.
  const outcome = ruleBody('.review-loop-round-outcome');
  for (const [property, value] of [['min-width', '0'], ['overflow', 'hidden'], ['text-overflow', 'ellipsis'], ['white-space', 'nowrap']]) {
    assert.match(outcome, new RegExp(`${property}\\s*:\\s*${value}\\s*;`));
  }
});

test('the header button remembers how the last loop ended: green when it was clean', () => {
  // The dot shows only until the outcome is seen; the glyph keeps it after.
  assert.match(ruleBody('.review-loop-button[data-review-loop=good]'), /color:\s*#34d399/);
  assert.match(ruleBody('.review-loop-dot.is-good'), /background:\s*#34d399/);
  for (const tone of ['warn', 'bad']) {
    assert.match(ruleBody(`.review-loop-button[data-review-loop=${tone}]`), /color:/);
  }
  // A running loop has its dot instead: the glyph is not tinted.
  assert.equal(css.includes('.review-loop-button[data-review-loop=running]'), false);
});
