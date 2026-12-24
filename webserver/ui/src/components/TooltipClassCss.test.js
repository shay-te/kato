import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { parse } from '@babel/parser';
import { traverseFast } from '@babel/types';

const ROOT = fileURLToPath(new URL('..', import.meta.url));
const css = readFileSync(join(ROOT, '../../static/css/app.css'), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '');

function sourceFiles(dir, out = []) {
  for (const name of readdirSync(dir)) {
    const full = join(dir, name);
    if (statSync(full).isDirectory()) { sourceFiles(full, out); continue; }
    if (/\.jsx?$/.test(name) && !/\.test\.jsx?$/.test(name)) { out.push(full); }
  }
  return out;
}

test('each tooltip modifier is handled by the shared positioning logic', () => {
  const placement = readFileSync(join(ROOT, 'utils/tooltipModel.js'), 'utf8');
  const used = new Map();
  for (const file of sourceFiles(ROOT)) {
    const text = readFileSync(file, 'utf8');
    // ``(?<![\w-])`` so a component's own prefixed class (``tab-tooltip-head``)
    // isn't mistaken for a bare ``[data-tooltip]`` positioning modifier.
    for (const match of text.matchAll(/(?<![\w-])tooltip-[a-z-]+\b/g)) {
      const where = used.get(match[0]) || new Set();
      where.add(file.slice(ROOT.length));
      used.set(match[0], where);
    }
  }
  assert.ok(used.size > 0, 'no tooltip classes found — did the scan break?');

  const missing = [];
  for (const [cls, files] of used) {
    if (!placement.includes('.' + cls)) {
      missing.push(cls + ' in ' + files.join(', '));
    }
  }
  assert.deepEqual(missing, []);
});

test('the chats button anchors its tooltip away from the panel edge', () => {
  // It sits near the chat panel's LEFT edge; the default centred anchor
  // hangs a 320px tooltip past that edge, where it is clipped.
  const source = readFileSync(join(ROOT, 'components/ChatsMenu.jsx'), 'utf8');
  assert.match(source, /tooltip-start/);
  assert.doesNotMatch(source, /tooltip-below/);
});

test('only the shared card renders a tooltip and no trigger creates another with CSS', () => {
  const owners = [];
  const nativeHints = [];
  for (const file of sourceFiles(ROOT)) {
    const source = readFileSync(file, 'utf8');
    if (!/tooltip|title|HoverMessage/.test(source)) { continue; }
    const path = file.slice(ROOT.length).replaceAll('\\', '/');
    const tree = parse(source, { sourceType: 'module', plugins: ['jsx'] });
    traverseFast(tree, (node) => {
      if (node.type === 'JSXAttribute' && node.name.name === 'role' && node.value?.value === 'tooltip') {
        owners.push(path + ':' + node.loc.start.line);
      }
      if (node.type === 'ObjectProperty' && node.key.name === 'glyphMarginHoverMessage') {
        nativeHints.push(path + ':' + node.loc.start.line);
      }
      if (node.type !== 'JSXOpeningElement' || node.name.type !== 'JSXIdentifier') { return; }
      const tag = node.name.name;
      if (!/^[a-z]/.test(tag) || tag === 'iframe') { return; }
      const title = node.attributes.find((attr) => attr.name?.name === 'title');
      if (title || tag === 'title') {
        nativeHints.push(path + ':' + (title || node).loc.start.line);
      }
    });
  }
  assert.deepEqual(owners.map((owner) => owner.split(':')[0]), ['components/TabTooltip.jsx'], owners.join(', '));
  assert.deepEqual(nativeHints, [], 'Use data-tooltip for hover help. ' + nativeHints.join(', '));
  assert.doesNotMatch(css, /content:\s*attr\((data-tooltip|title)\)/);
  assert.doesNotMatch(css, /\[data-tooltip\][^{]*\{[^}]*position:/);
});
