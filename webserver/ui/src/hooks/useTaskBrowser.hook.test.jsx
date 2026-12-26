import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { BROWSER_CLOSE_MS, useTaskBrowser } from './useTaskBrowser.js';

beforeEach(() => {
  window.localStorage.clear();
  window.matchMedia = () => { return { matches: true }; };
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
  delete window.matchMedia;
});

function open() {
  const view = renderHook((task) => { return useTaskBrowser(task); }, { initialProps: 'A' });
  act(() => { view.result.current.toggle(); });
  return view;
}

function wait() {
  act(() => { vi.advanceTimersByTime(BROWSER_CLOSE_MS); });
}

test('the pane stays on screen while it slides out, then closes', () => {
  const { result } = open();
  act(() => { result.current.hide(); });
  expect([result.current.visible, result.current.closing]).toEqual([true, true]);
  wait();
  expect([result.current.visible, result.current.closing]).toEqual([false, false]);
  expect(result.current.tabs).toHaveLength(1);
});

test('closing the last tab slides the pane out before the tab goes', () => {
  const { result } = open();
  act(() => { result.current.close(result.current.tabs[0].key); });
  expect(result.current.closing).toBe(true);
  wait();
  expect(result.current.tabs).toHaveLength(0);
});

test('the pane button during the slide keeps the pane open', () => {
  const { result } = open();
  act(() => { result.current.hide(); });
  act(() => { result.current.toggle(); });
  wait();
  expect([result.current.visible, result.current.closing]).toEqual([true, false]);
});

test('a new tab during the slide opens after the close, not before it', () => {
  const { result } = open();
  act(() => { result.current.close(result.current.tabs[0].key); });
  act(() => { result.current.add(); });
  wait();
  expect(result.current.visible).toBe(true);
  expect(result.current.tabs).toHaveLength(1);
});

test('a task switch during the slide still closes only the task it was asked on', () => {
  const view = open();
  act(() => { view.result.current.hide(); });
  view.rerender('B');
  expect(view.result.current.closing).toBe(false);
  wait();
  view.rerender('A');
  expect(view.result.current.visible).toBe(false);
});
