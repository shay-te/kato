import { describe, expect, test } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import ImageDiff from './ImageDiff.jsx';
import { parseRepoDiffs } from '../diffModel.js';

const binary = (header, index, from, to) => (
  `diff --git a/logo.png b/logo.png\n${header}index ${index}\nBinary files ${from} and ${to} differ\n`
);
const DELETED = binary('deleted file mode 100644\n', 'db22765..0000000', 'a/logo.png', '/dev/null');
const ADDED = binary('new file mode 100644\n', '0000000..db22765', '/dev/null', 'b/logo.png');
const CHANGED = binary('', 'db22765..aa11bb2 100644', 'a/logo.png', 'b/logo.png');

const parsed = (diff) => parseRepoDiffs({ diffs: [{ repo_id: 'r', cwd: '/w/r', diff }] })[0].files[0];

function shown(diff) {
  render(<ImageDiff file={parsed(diff)} repoId="r" repoCwd="/w/r" taskId="T-1" />);
  return screen.queryAllByRole('img').map((image) => image.getAttribute('src'));
}

describe('a binary file says what happened to it', () => {
  test.each([[DELETED, 'delete'], [ADDED, 'add'], [CHANGED, 'modify']])('%#', (diff, type) => {
    expect(parsed(diff).type).toBe(type);
  });
});

describe('a changed picture is shown', () => {
  test('deleted: as it was', () => {
    const sources = shown(DELETED);
    expect(sources).toHaveLength(1);
    expect(sources[0]).toContain('/base-file/raw?repo=r&path=logo.png');
    expect(screen.getByText('Deleted')).toBeTruthy();
  });

  test('added: as it is', () => {
    const sources = shown(ADDED);
    expect(sources).toHaveLength(1);
    expect(sources[0]).toContain('/file/raw?path=%2Fw%2Fr%2Flogo.png');
  });

  test('changed: both, and one that fails to load says so', () => {
    expect(shown(CHANGED)).toHaveLength(2);
    fireEvent.error(screen.getByAltText('Before: logo.png'));
    expect(screen.getByText('This image could not be loaded.')).toBeTruthy();
  });
});
