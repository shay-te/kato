import { afterEach, describe, expect, test, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { useFileSelection } from './useFileSelection.js';
import { toast } from '../stores/toastStore.js';

function Target({ onFiles }) {
  const { dropProps } = useFileSelection(onFiles);
  return <div data-testid="target" {...dropProps} />;
}

function drop(dataTransfer) {
  const onFiles = vi.fn();
  render(<Target onFiles={onFiles} />);
  fireEvent.drop(screen.getByTestId('target'), { dataTransfer });
  return onFiles;
}

describe('useFileSelection drop', () => {
  afterEach(() => { vi.restoreAllMocks(); });

  test('takes a file offered only as an item', () => {
    const file = new File(['x'], 'photo.png', { type: 'image/png' });
    const onFiles = drop({ types: ['Files'], files: [], items: [{ getAsFile: () => file }] });
    expect(onFiles).toHaveBeenCalledWith([file]);
  });

  test('says so when the drag carried no file', () => {
    const show = vi.spyOn(toast, 'show').mockImplementation(() => {});
    const onFiles = drop({ types: ['Files'], files: [], items: [] });
    expect(onFiles).not.toHaveBeenCalled();
    expect(show).toHaveBeenCalledWith(expect.objectContaining({ title: 'Nothing was added' }));
  });

  test('leaves a text drag alone', () => {
    const show = vi.spyOn(toast, 'show').mockImplementation(() => {});
    expect(drop({ types: ['text/plain'], files: [] })).not.toHaveBeenCalled();
    expect(show).not.toHaveBeenCalled();
  });
});
