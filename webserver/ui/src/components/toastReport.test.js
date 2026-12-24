import test from 'node:test';
import assert from 'node:assert/strict';
import { repoReport, repoRow, toastGlyph } from './toastReport.js';

test('repository reports preserve the same plain text for mixed outcomes', () => {
  const lines = [
    'Summary',
    repoRow('success', { repository_id: 'client' }, 'pushed'),
    repoRow('error', { repository_id: 'api' }, 'failed:\ncheck branch'),
  ];
  assert.deepEqual(repoReport(lines), {
    message: 'Summary\n✓ client: pushed\n✗ api: failed:\ncheck branch',
    repoRows: lines,
  });
});

test('plain text uses the original presentation and default info glyph', () => {
  assert.deepEqual(repoReport(['• no repositories in workspace']), { message: '• no repositories in workspace' });
  assert.equal(toastGlyph('info'), 'ℹ');
});
