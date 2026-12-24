// The chat reads none of the fields the server trims from replayed history.
//
// ``_history_raw_for_chat`` in webserver/kato_webserver/app.py drops fields of
// every replayed transcript record before it is sent: a long chat's replay was
// 14.6 MB on every connect, and more than half of it was fields nothing in this
// UI touched. The risk of trimming is a later feature that starts reading one of
// them and silently gets nothing from history — so this fails first. Take the
// field off the server's list, then read it here.
//
// ``cwd``, ``slug`` and ``usage`` are trimmed too but are too common as words to
// scan for; the token-count names below stand in for ``message.usage``.
//
// The same applies to the CONTENT-BLOCK payloads the server now strips — an
// image block's ``source.data`` and a thinking block's ``thinking`` /
// ``signature`` (together 84% of a measured 37.5 MB replay). Every one of
// those names is far too common to scan for here: ``data`` and ``thinking``
// appear all over the UI, and ``signature`` is a parameter name in api.js.
// Those are pinned server-side instead, in
// ``webserver/tests/test_app.py`` — the block itself always survives, so the
// log can still count images and pair tool results.

import test from 'node:test';
import assert from 'node:assert/strict';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { parse } from '@babel/parser';
import { traverseFast } from '@babel/types';

const SRC = fileURLToPath(new URL('.', import.meta.url));
const TRIMMED_FIELDS = [
  'toolUseResult', 'parentUuid', 'gitBranch', 'userType', 'promptId',
  'sourceToolAssistantUUID', 'isSidechain',
  'input_tokens', 'output_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens',
];

function uiSourceFiles(dir) {
  const files = [];
  for (const name of readdirSync(dir)) {
    if (name === 'node_modules' || name === '__fixtures__') { continue; }
    const path = join(dir, name);
    if (statSync(path).isDirectory()) {
      files.push(...uiSourceFiles(path));
    } else if (/\.(js|jsx)$/.test(name) && !/\.test\.(js|jsx)$/.test(name)) {
      files.push(path);
    }
  }
  return files;
}

test('no UI source reads a field the server trims from replayed history', () => {
  const offenders = [];
  for (const file of uiSourceFiles(SRC)) {
    const text = readFileSync(file, 'utf8');
    for (const field of TRIMMED_FIELDS) {
      if (new RegExp(`\\b${field}\\b`).test(text)) {
        offenders.push(`${file.slice(SRC.length)} reads ${field}`);
      }
    }
  }
  assert.deepEqual(offenders, [], 'the server strips these from replayed history — see _history_raw_for_chat');
});

test('the scan actually reads the UI source', () => {
  // A scan over an empty or moved directory would pass while checking nothing.
  assert.ok(uiSourceFiles(SRC).length > 100);
});

test('only submitShortcut handles Cmd/Ctrl+Enter in multiline inputs', () => {
  const violations = [];
  for (const path of uiSourceFiles(SRC)) {
    const file = path.slice(SRC.length).replaceAll('\\', '/');
    const source = readFileSync(path, 'utf8');
    if (file === 'utils/submitShortcut.js' || !source.includes('Enter') || !/metaKey|ctrlKey/.test(source)) { continue; }
    traverseFast(parse(source, { sourceType: 'module', plugins: ['jsx'] }), (node) => {
      if (node.type !== 'LogicalExpression') { return; }
      let enter = false;
      let modifier = false;
      traverseFast(node, (part) => {
        if (part.type === 'StringLiteral' && part.value === 'Enter') { enter = true; }
        if (part.type === 'MemberExpression' && ['metaKey', 'ctrlKey'].includes(part.property.name)) { modifier = true; }
      });
      if (enter && modifier) {
        violations.push(`${file}:${node.loc.start.line}`);
      }
    });
  }
  assert.deepEqual(violations, [], 'use submitOnShortcut for Cmd/Ctrl+Enter');
});

test('local files are selected, decoded and previewed only by their owners', () => {
  const violations = [];
  for (const path of uiSourceFiles(SRC)) {
    const source = readFileSync(path, 'utf8');
    if (!/files|readAsText|ObjectURL|readBrowserDocument/.test(source)) { continue; }
    const file = path.slice(SRC.length).replaceAll('\\', '/');
    traverseFast(parse(source, { sourceType: 'module', plugins: ['jsx'] }), (node) => {
      const member = ['MemberExpression', 'OptionalMemberExpression'].includes(node.type);
      const method = member && (node.property.name || node.property.value);
      const picks = method === 'files' && ['target', 'currentTarget', 'dataTransfer'].includes(node.object.property?.name);
      const preview = ['createObjectURL', 'revokeObjectURL'].includes(method)
        || (node.type === 'CallExpression' && node.callee.name === 'readBrowserDocument');
      if ((picks && file !== 'hooks/useFileSelection.js')
        || (method === 'readAsText' && file !== 'utils/textAttachment.js')
        || (preview && file !== 'components/BrowserDocument.jsx')) {
        violations.push(`${file}:${node.loc.start.line}`);
      }
    });
  }
  assert.deepEqual(violations, []);
});

test('only CommandOutput loads tool logs, HtmlPreview renders documents and BrowserPage embeds URLs', () => {
  const violations = [];
  for (const path of uiSourceFiles(SRC)) {
    const source = readFileSync(path, 'utf8');
    if (!/fetch(?:Tool|Background)Output|srcDoc|iframe|\/api\/browser\/session/.test(source)) { continue; }
    const file = path.slice(SRC.length).replaceAll('\\', '/');
    traverseFast(parse(source, { sourceType: 'module', plugins: ['jsx'] }), (node) => {
      const loadsLog = node.type === 'CallExpression'
        && ['fetchToolOutput', 'fetchBackgroundOutput'].includes(node.callee.name);
      const rendersDocument = node.type === 'JSXAttribute' && node.name.name === 'srcDoc';
      const opensBrowser = node.type === 'StringLiteral' && node.value === '/api/browser/session';
      const embedsPage = node.type === 'JSXOpeningElement' && node.name.name === 'iframe'
        && !node.attributes.some((attr) => attr.name?.name === 'srcDoc');
      if ((loadsLog && file !== 'components/CommandOutput.jsx')
        || (opensBrowser && file !== 'components/localBrowser.js')
        || (embedsPage && file !== 'components/BrowserPage.jsx')
        || (rendersDocument && file !== 'components/HtmlPreview.jsx')) {
        violations.push(`${file}:${node.loc.start.line}`);
      }
    });
  }
  assert.deepEqual(violations, []);
});
