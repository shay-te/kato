// Tests for usePlanWatch — polls the active task's plan.md and fires
// ``onFreshPlan`` ONLY when a strictly-newer plan appears (after a
// baseline is established), so switching to a task with an existing plan
// never yanks the centre pane.

import { describe, test, expect, vi, beforeEach } from 'vitest';
import { renderHook, act } from '@testing-library/react';

vi.mock('../api.js', () => ({
  fetchSessionPlan: vi.fn(),
}));

import { fetchSessionPlan } from '../api.js';
import { usePlanWatch } from './usePlanWatch.js';

beforeEach(() => {
  fetchSessionPlan.mockReset();
});

describe('usePlanWatch', () => {
  test('exposes plan content + availability for the task', async () => {
    vi.useFakeTimers();
    try {
      fetchSessionPlan.mockResolvedValue(
        { exists: true, content: '# Plan', mtime: 10 });
      const { result } = renderHook(() => usePlanWatch('T1', () => {}));
      // Not read yet: the plan tab draws nothing rather than "No plan yet".
      expect(result.current.loaded).toBe(false);
      await act(async () => { await vi.advanceTimersByTimeAsync(0); });
      expect(result.current.content).toBe('# Plan');
      expect(result.current.available).toBe(true);
      expect(result.current.loaded).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  });

  test('does NOT auto-open on the first observation of an existing plan', async () => {
    vi.useFakeTimers();
    try {
      const onFresh = vi.fn();
      fetchSessionPlan.mockResolvedValue(
        { exists: true, content: '# Plan', mtime: 10 });
      renderHook(() => usePlanWatch('T1', onFresh));
      await act(async () => { await vi.advanceTimersByTimeAsync(0); });
      // First tick = baseline only.
      expect(onFresh).not.toHaveBeenCalled();
      // Second tick, same mtime → still no open.
      await act(async () => { await vi.advanceTimersByTimeAsync(5_000); });
      expect(onFresh).not.toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });

  test('auto-opens when a strictly-newer plan appears', async () => {
    vi.useFakeTimers();
    try {
      const onFresh = vi.fn();
      fetchSessionPlan
        .mockResolvedValueOnce({ exists: false, content: '', mtime: 0 })
        .mockResolvedValue({ exists: true, content: '# Fresh', mtime: 20 });
      renderHook(() => usePlanWatch('T1', onFresh));
      // First tick: no plan → baseline 0.
      await act(async () => { await vi.advanceTimersByTimeAsync(0); });
      expect(onFresh).not.toHaveBeenCalled();
      // Next tick: a new plan lands (mtime 20 > 0) → auto-open once.
      await act(async () => { await vi.advanceTimersByTimeAsync(5_000); });
      expect(onFresh).toHaveBeenCalledTimes(1);
      expect(onFresh).toHaveBeenCalledWith('T1');
    } finally {
      vi.useRealTimers();
    }
  });

  test('does not poll when there is no task', async () => {
    renderHook(() => usePlanWatch('', () => {}));
    await act(async () => { await Promise.resolve(); });
    expect(fetchSessionPlan).not.toHaveBeenCalled();
  });

  test('offers the held plan timestamp so an unchanged plan is not re-sent', async () => {
    vi.useFakeTimers();
    try {
      fetchSessionPlan.mockResolvedValue(
        { exists: true, content: '# Plan', mtime: 10 });
      renderHook(() => usePlanWatch('T1', () => {}));

      // Nothing held yet on the first look.
      await act(async () => { await vi.advanceTimersByTimeAsync(0); });
      expect(fetchSessionPlan).toHaveBeenLastCalledWith('T1', { knownMtime: 0 });

      // The next poll offers what is on screen, so the server can answer
      // "still that one" instead of re-sending the whole plan.
      await act(async () => { await vi.advanceTimersByTimeAsync(5_000); });
      expect(fetchSessionPlan).toHaveBeenLastCalledWith('T1', { knownMtime: 10 });
    } finally {
      vi.useRealTimers();
    }
  });

  test('an unchanged answer keeps the plan already on screen', async () => {
    vi.useFakeTimers();
    try {
      const onFresh = vi.fn();
      fetchSessionPlan
        .mockResolvedValueOnce({ exists: true, content: '# Plan', mtime: 10 })
        .mockResolvedValue({ exists: true, mtime: 10, unchanged: true });
      const { result } = renderHook(() => usePlanWatch('T1', onFresh));
      await act(async () => { await vi.advanceTimersByTimeAsync(0); });
      expect(result.current.content).toBe('# Plan');

      await act(async () => { await vi.advanceTimersByTimeAsync(5_000); });

      // No content came back, so the pane keeps what it has — and nothing
      // advanced, so the centre pane must not be yanked open either.
      expect(result.current.content).toBe('# Plan');
      expect(result.current.available).toBe(true);
      expect(onFresh).not.toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });

  test('the agent ticking a milestone refreshes the plan but never opens it', async () => {
    // The agent ticks the plan's progress checklist in plan.md as it works.
    // That moves ``mtime`` every milestone; following it would yank the
    // centre pane onto the plan each time. Only a NEW capture opens it.
    vi.useFakeTimers();
    try {
      const onFresh = vi.fn();
      fetchSessionPlan
        .mockResolvedValueOnce({
          exists: true, content: '- [ ] a\n- [ ] b', mtime: 10, captured_mtime: 10,
        })
        .mockResolvedValueOnce({
          exists: true, content: '- [x] a\n- [ ] b', mtime: 20, captured_mtime: 10,
        })
        .mockResolvedValue({
          exists: true, content: '- [x] a\n- [x] b', mtime: 30, captured_mtime: 10,
        });
      const { result } = renderHook(() => usePlanWatch('T1', onFresh));
      await act(async () => { await vi.advanceTimersByTimeAsync(0); });
      await act(async () => { await vi.advanceTimersByTimeAsync(5_000); });
      expect(result.current.content).toBe('- [x] a\n- [ ] b');
      await act(async () => { await vi.advanceTimersByTimeAsync(5_000); });
      expect(result.current.content).toBe('- [x] a\n- [x] b');
      expect(onFresh).not.toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });

  test('a new plan captured after ticks still auto-opens', async () => {
    vi.useFakeTimers();
    try {
      const onFresh = vi.fn();
      fetchSessionPlan
        .mockResolvedValueOnce({
          exists: true, content: '- [ ] a', mtime: 10, captured_mtime: 10,
        })
        .mockResolvedValueOnce({
          exists: true, content: '- [x] a', mtime: 20, captured_mtime: 10,
        })
        .mockResolvedValue({
          exists: true, content: '# Revised\n- [x] a\n- [ ] c', mtime: 30, captured_mtime: 30,
        });
      renderHook(() => usePlanWatch('T1', onFresh));
      await act(async () => { await vi.advanceTimersByTimeAsync(0); });
      await act(async () => { await vi.advanceTimersByTimeAsync(5_000); });
      expect(onFresh).not.toHaveBeenCalled();
      await act(async () => { await vi.advanceTimersByTimeAsync(5_000); });
      expect(onFresh).toHaveBeenCalledTimes(1);
      expect(onFresh).toHaveBeenCalledWith('T1');
    } finally {
      vi.useRealTimers();
    }
  });
});
