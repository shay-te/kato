import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const css = readFileSync(
  new URL('../../../static/css/app.css', import.meta.url),
  'utf8',
);

function ruleBody(selector) {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const match = css.match(new RegExp(`${escaped}\\s*\\{([^}]*)\\}`));
  assert.ok(match, `expected ${selector} rule to exist`);
  return match[1];
}

function assertDeclaration(body, property, value) {
  const declaration = new RegExp(`${property}\\s*:\\s*${value}\\s*;`);
  assert.match(body, declaration);
}

// The three main-screen panels read as separated rounded cards. These
// pin the shell geometry: without the gutter (padding + column-gap) the
// cards touch and the rounded corners are invisible.
test('the top-tabs shell puts an 8px gutter around and between the panels', () => {
  const body = ruleBody('#layout.has-top-tabs');

  assertDeclaration(body, 'column-gap', '8px');
  assertDeclaration(body, 'padding', '0 8px 8px');
});

test('opening the right pane slides it in from the right unless motion is reduced', () => {
  assertDeclaration(ruleBody('#layout.has-browser'), 'overflow', 'clip');
  const pane = ruleBody('#layout.has-browser > .browser-pane');
  assertDeclaration(pane, 'animation', 'browser-pane-in 220ms ease-out');
  assert.match(css, /@media \(prefers-reduced-motion: no-preference\)\s*\{\s*#layout\.has-browser > \.browser-pane\s*\{/);
  assert.match(css, /@keyframes browser-pane-in\s*\{\s*from\s*\{\s*transform: translateX\(calc\(100% \+ 8px\)\)/);
});

test('the task header stays full-bleed above the cards, in the first row', () => {
  // Negative horizontal margins cancel the shell padding; the header also
  // carries the vertical gutter down to the panel tops.
  const header = ruleBody('#layout.has-top-tabs > #task-header-slot');
  assertDeclaration(header, 'margin', '0 -8px 8px');
  assertDeclaration(header, 'grid-row', '1');
  // Two rows only: the tasks menu left the grid.
  assertDeclaration(ruleBody('#layout.has-top-tabs'), 'grid-template-rows', 'auto minmax\\(0, 1fr\\)');
});

test('the tasks rail is always there, and the page gives up only its collapsed width', () => {
  // Out of the grid, top to bottom of the screen (there is no app bar).
  const menu = ruleBody('.tabs-pane-side');
  assertDeclaration(menu, 'position', 'fixed');
  assertDeclaration(menu, 'left', '0');
  assertDeclaration(menu, 'top', '0');
  assertDeclaration(menu, 'width', '118px');
  // 118px unless the menu is PINNED (docked: then the page gives up the
  // pinned width, which TabList sets in --task-rail-docked-width).
  assertDeclaration(ruleBody('#root'), 'padding-left', 'var\\(--task-rail-docked-width, 118px\\)');
  // Over everything on the page; dialogs still cover it.
  const z = Number(menu.match(/z-index:\s*(\d+)/)[1]);
  assert.ok(z > 60 && z < 999, `menu z-index ${z} must clear page chrome and stay under dialogs`);
  // Never clipped: the footer's hover labels are drawn beside their controls.
  assert.doesNotMatch(menu, /overflow/);
  assert.doesNotMatch(menu, /visibility:\s*hidden/);
});

test('expanded, the rail lays over the page: wider, with nothing in the grid moving', () => {
  const open = ruleBody('.tabs-pane-side.is-open');
  // 360px unless the operator dragged a pinned menu to another width.
  assertDeclaration(open, 'width', 'min\\(var\\(--task-rail-open-width, 360px\\), 90vw\\)');
  assert.doesNotMatch(open, /padding|margin|left/);
});

test('collapsed, a row is its dot and code, at the height it has expanded', () => {
  for (const hidden of ['tab-label-title', 'tab-rename-btn', 'tab-pin-btn', 'tab-forget-btn', 'tab-subtasks-toggle']) {
    assert.match(css, new RegExp(`\\.tabs-pane-side:not\\(\\.is-open\\) \\.tab \\.${hidden}[,\\s][^{]*\\{[^}]*display:\\s*none`));
  }
  assertDeclaration(ruleBody('.tabs-pane-side .tab'), 'min-height', 'calc\\(16px \\+ 2 \\* 6px \\+ 2px\\)');
});

test('collapsed, a row is bare — but the task on screen, one waiting for you, a pinned one and a kato:auto-wait one keep their box', () => {
  const bare = ruleBody('.tabs-pane-side:not(.is-open) .tab:not(.active):not(.needs-attention):not(.is-pinned):not(.is-auto-wait):not(:hover)');
  assertDeclaration(bare, 'background', 'transparent');
  assertDeclaration(bare, 'border-color', 'transparent');
});

test('the footer\'s icons stay three to a row in both widths', () => {
  assertDeclaration(ruleBody('.task-menu-footer-icons'), 'grid-template-columns', 'repeat\\(3, 28px\\)');
  assertDeclaration(ruleBody('.task-menu-footer'), 'margin-top', 'auto');
});

test('every panel is an outlined, rounded card', () => {
  // One shared rule for all three panels — see components/PanelCard.jsx.
  const body = ruleBody('.panel-card');

  assertDeclaration(body, 'border', '1px solid #2a2a2a');
  assertDeclaration(body, 'border-radius', '12px');
  // The resize handle anchors to the card, not the layout.
  assertDeclaration(body, 'position', 'relative');
});

test('panel content, not the card, clips to the rounded corners', () => {
  // Clipping on the card itself would cut off the resize handle, which
  // deliberately sits out in the gutter beside it.
  const body = ruleBody('.panel-card-content');

  assertDeclaration(body, 'overflow', 'hidden');
  assertDeclaration(body, 'border-radius', 'inherit');
  assertDeclaration(body, 'flex', '1');
});

test('the plan board columns fill the centre pane below the tabs and leave long plans scrollable', () => {
  assert.match(css, /\.center-pane-with-tabs > #plan-queue-pane[^{]*\{[^}]*flex: 1;/);
  assert.match(css, /\.plan-queue-pane-body[^{]*\{[^}]*overflow: auto;/);
  assertDeclaration(ruleBody('.plan-queue-body'), 'min-height', '100%');
  assertDeclaration(ruleBody('.plan-board'), 'flex-grow', '1');
  assertDeclaration(ruleBody('.plan-board-columns'), 'flex-grow', '1');
});

test('the resize handles sit in the gutter between cards', () => {
  // One shared rule; the ids only say which card edge they hang off.
  const shared = ruleBody('.pane-resizer');

  assertDeclaration(shared, 'width', '10px');
  assertDeclaration(shared, 'cursor', 'col-resize');
  assertDeclaration(ruleBody('#left-pane-resizer'), 'right', '-9px');
  assertDeclaration(ruleBody('#right-pane-resizer'), 'left', '-9px');
});

test('the handle shows a dot grip that lights up on hover and drag', () => {
  // The grip is the "draggable" affordance; without it the gutter reads
  // as dead space. Dots are currentColor so the states only move color.
  const grip = ruleBody('.pane-resizer-grip');
  assertDeclaration(grip, 'color', '#737373');
  assertDeclaration(grip, 'background-image', 'radial-gradient\\(circle, currentColor[^;]*');

  const active = ruleBody(
    '.pane-resizer:hover .pane-resizer-grip,\n.pane-resizer.is-dragging .pane-resizer-grip',
  );
  assertDeclaration(active, 'color', '#0a84ff');
});

test('only the handle being dragged turns blue', () => {
  // The active visual keys off .is-dragging (one handle), NOT the global
  // .kato-resizing body class — that lit up the other pane's handle too.
  assertDeclaration(ruleBody('.pane-resizer.is-dragging::before'), 'background', '#0a84ff');

  const global = ruleBody('body.kato-resizing');
  assertDeclaration(global, 'cursor', 'col-resize');
  assert.doesNotMatch(
    css,
    /body\.kato-resizing\s+\.pane-resizer/,
    'kato-resizing must not paint any handle — it is document ergonomics only',
  );
});

test('the centre panes drop their own side dividers inside the card', () => {
  const body = ruleBody('.center-pane-with-tabs > .diff-pane');

  assertDeclaration(body, 'border-left', '0');
  assertDeclaration(body, 'border-right', '0');
});
