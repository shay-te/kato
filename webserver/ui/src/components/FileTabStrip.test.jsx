// Tests for FileTabStrip — the VS Code-style row of open-file tabs
// above the centre editor/diff pane. Renders nothing with no open
// tabs; otherwise one pill per tab (file/diff icon, basename label,
// close button); click selects, close button closes, middle-click
// closes, Ctrl/Cmd+W closes the focused tab.

import TooltipLayer from './TooltipLayer.jsx';
import { beforeEach, describe, test, expect, vi } from 'vitest';
import { render, screen, fireEvent, within, act } from '@testing-library/react';

import FileTabStrip from './FileTabStrip.jsx';
import { taskTooltipModelFor } from '../utils/taskTooltipModel.js';
import { MAXIMIZED_PANE, readMaximizedPane, writeMaximizedPane, _resetMaximizedPanePref } from '../utils/maximizedPanePref.js';


function tab(overrides = {}) {
  return {
    key: 'client::src/auth.py',
    taskId: 'T1',
    absolutePath: '/wks/T1/client/src/auth.py',
    relativePath: 'src/auth.py',
    repoId: 'client',
    view: 'file',
    ...overrides,
  };
}


describe('FileTabStrip', () => {
  test('renders nothing when there are no open tabs', () => {
    const { container } = render(
      <FileTabStrip tabs={[]} activeKey={null} onSelect={() => {}} onClose={() => {}} />,
    );
    expect(container.firstChild).toBeNull();
  });

  test('renders the strip for loop tabs alone, even with no file tabs open', () => {
    const { container } = render(
      <FileTabStrip
        tabs={[]} activeKey={null} onSelect={() => {}} onClose={() => {}}
        reviewLoopTabs={[{ taskId: 'UNA-9', tone: 'running' }]}
      />,
    );
    expect(container.querySelector('.file-tab-strip')).not.toBeNull();
    expect(screen.getByText('UNA-9')).toBeInTheDocument();
  });

  test('renders one tab per open file, showing the basename', () => {
    render(
      <FileTabStrip
        tabs={[tab(), tab({ key: 'client::src/other.py', relativePath: 'src/other.py' })]}
        activeKey="client::src/auth.py"
        onSelect={() => {}}
        onClose={() => {}}
      />,
    );
    expect(screen.getByText('auth.py')).toBeInTheDocument();
    expect(screen.getByText('other.py')).toBeInTheDocument();
  });

  test('the active tab gets the "active" class, the other does not', () => {
    const { container } = render(
      <FileTabStrip
        tabs={[tab(), tab({ key: 'client::src/other.py', relativePath: 'src/other.py' })]}
        activeKey="client::src/auth.py"
        onSelect={() => {}}
        onClose={() => {}}
      />,
    );
    const tabs = container.querySelectorAll('.file-tab');
    expect(tabs[0].className).toContain('active');
    expect(tabs[1].className).not.toContain('active');
  });

  test('clicking a tab calls onSelect with its key', () => {
    const onSelect = vi.fn();
    render(
      <FileTabStrip tabs={[tab()]} activeKey={null} onSelect={onSelect} onClose={() => {}} />,
    );
    fireEvent.click(screen.getByText('auth.py'));
    expect(onSelect).toHaveBeenCalledWith('client::src/auth.py');
  });

  test('clicking the close button calls onClose, not onSelect', () => {
    const onSelect = vi.fn();
    const onClose = vi.fn();
    render(
      <FileTabStrip tabs={[tab()]} activeKey={null} onSelect={onSelect} onClose={onClose} />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Close auth.py' }));
    expect(onClose).toHaveBeenCalledWith('client::src/auth.py');
    expect(onSelect).not.toHaveBeenCalled();
  });

  test('middle-click on the tab closes it', () => {
    const onClose = vi.fn();
    render(
      <FileTabStrip tabs={[tab()]} activeKey={null} onSelect={() => {}} onClose={onClose} />,
    );
    fireEvent(
      screen.getByText('auth.py'),
      new MouseEvent('auxclick', { button: 1, bubbles: true, cancelable: true }),
    );
    expect(onClose).toHaveBeenCalledWith('client::src/auth.py');
  });

  test('right-click (auxclick button 2) does NOT close the tab', () => {
    const onClose = vi.fn();
    render(
      <FileTabStrip tabs={[tab()]} activeKey={null} onSelect={() => {}} onClose={onClose} />,
    );
    fireEvent(
      screen.getByText('auth.py'),
      new MouseEvent('auxclick', { button: 2, bubbles: true, cancelable: true }),
    );
    expect(onClose).not.toHaveBeenCalled();
  });

  test('Ctrl+W on a focused tab closes it', () => {
    const onClose = vi.fn();
    render(
      <FileTabStrip tabs={[tab()]} activeKey={null} onSelect={() => {}} onClose={onClose} />,
    );
    fireEvent.keyDown(screen.getByText('auth.py'), { key: 'w', ctrlKey: true });
    expect(onClose).toHaveBeenCalledWith('client::src/auth.py');
  });

  test('the title attribute shows the full repo/path, not just the basename', () => {
    render(
      <FileTabStrip tabs={[tab()]} activeKey={null} onSelect={() => {}} onClose={() => {}} />,
    );
    expect(screen.getByLabelText('client/src/auth.py')).toBeInTheDocument();
  });

  test('a vertical mouse wheel scrolls the strip horizontally (useHorizontalWheelScroll wired up)', () => {
    const { container } = render(
      <FileTabStrip
        tabs={[tab(), tab({ key: 'client::src/other.py', relativePath: 'src/other.py' })]}
        activeKey={null}
        onSelect={() => {}}
        onClose={() => {}}
      />,
    );
    const strip = container.querySelector('.file-tab-strip');
    Object.defineProperty(strip, 'scrollLeft', { value: 0, writable: true });
    Object.defineProperty(strip, 'clientWidth', { value: 100 });
    Object.defineProperty(strip, 'scrollWidth', { value: 500 });
    const event = new WheelEvent('wheel', {
      deltaY: 50, deltaX: 0, bubbles: true, cancelable: true,
    });
    strip.dispatchEvent(event);
    expect(strip.scrollLeft).toBe(50);
    expect(event.defaultPrevented).toBe(true);
  });

  test('a diff-view tab and a file-view tab render distinct icons', () => {
    const { container } = render(
      <FileTabStrip
        tabs={[tab(), tab({ key: 'client::src/other.py', relativePath: 'src/other.py', view: 'diff' })]}
        activeKey={null}
        onSelect={() => {}}
        onClose={() => {}}
      />,
    );
    const tabs = container.querySelectorAll('.file-tab');
    // File view → plain file icon; diff view → the change-kind glyph the
    // file tree uses (this fixture has no kind, so it falls back to edit).
    expect(tabs[0].querySelector('svg[data-icon]').getAttribute('data-icon')).toBe('file');
    expect(tabs[1].querySelector('.diff-file-row-kind')).toBeInTheDocument();
  });

  test('THE REGRESSION: wheel scroll still works after the FIRST tab opens (component starts with zero tabs)', () => {
    // The real-world sequence every time: FileTabStrip renders `null`
    // (no tabs open yet) BEFORE the operator opens their first file —
    // it never starts already populated. A plain useRef + useEffect
    // hook only runs its attach-effect once, on that first (empty,
    // no DOM node) render, and never re-runs once the strip actually
    // mounts — so the wheel listener silently never attached. This is
    // the exact transition that must be exercised, not just "render
    // with tabs already present" (which happened to mask the bug).
    const { container, rerender } = render(
      <FileTabStrip tabs={[]} activeKey={null} onSelect={() => {}} onClose={() => {}} />,
    );
    expect(container.querySelector('.file-tab-strip')).toBeNull();

    rerender(
      <FileTabStrip tabs={[tab()]} activeKey={null} onSelect={() => {}} onClose={() => {}} />,
    );
    const strip = container.querySelector('.file-tab-strip');
    Object.defineProperty(strip, 'scrollLeft', { value: 0, writable: true });
    Object.defineProperty(strip, 'clientWidth', { value: 100 });
    Object.defineProperty(strip, 'scrollWidth', { value: 500 });
    const event = new WheelEvent('wheel', {
      deltaY: 50, deltaX: 0, bubbles: true, cancelable: true,
    });
    strip.dispatchEvent(event);
    expect(strip.scrollLeft).toBe(50);
    expect(event.defaultPrevented).toBe(true);
  });
});

describe('FileTabStrip — diff/file view toggle', () => {

  // The diff pane used to carry its own "View file (no diff)" button in a
  // header that also repeated this tab's filename. The switch moved onto
  // the tab — first onto its leading icon, which turned out to be
  // undiscoverable (a file-type glyph reads as decoration, not a control),
  // and now onto its own button in the trailing action group beside the
  // close X. The leading icon is back to pure status.
  function renderStrip(props = {}) {
    return render(
      <FileTabStrip
        tabs={[tab(props.tab || {})]}
        activeKey={null}
        onSelect={props.onSelect || (() => {})}
        onClose={() => {}}
        onToggleView={props.onToggleView}
      />,
    );
  }

  test('the toggle switches a diff tab to the whole-file view', () => {
    const onToggleView = vi.fn();
    renderStrip({ tab: { view: 'diff' }, onToggleView });

    fireEvent.click(screen.getByRole('button', { name: /whole auth\.py file/i }));
    expect(onToggleView).toHaveBeenCalledWith('client::src/auth.py');
  });

  test('and switches a file tab back to the diff', () => {
    const onToggleView = vi.fn();
    renderStrip({ tab: { view: 'file' }, onToggleView });

    fireEvent.click(screen.getByRole('button', { name: /view the diff/i }));
    expect(onToggleView).toHaveBeenCalledWith('client::src/auth.py');
  });

  test('toggling does not also select the tab underneath', () => {
    const onSelect = vi.fn();
    renderStrip({ tab: { view: 'diff' }, onToggleView: vi.fn(), onSelect });

    fireEvent.click(screen.getByRole('button', { name: /whole auth\.py file/i }));
    expect(onSelect).not.toHaveBeenCalled();
  });

  test('the toggle sits in the trailing action group, beside the close X', () => {
    // Discoverability is the whole point of the move: a tab's controls
    // live on its right edge, so that is where operators look for one.
    const { container } = renderStrip({
      tab: { view: 'file' }, onToggleView: vi.fn(),
    });
    // The leading status glyph is a bare <svg> (Icon), so read the class
    // attribute rather than .className (an SVGAnimatedString on SVG nodes).
    const controls = [...container.querySelectorAll('.file-tab > *')]
      .map((el) => `${el.tagName.toLowerCase()}.${el.getAttribute('class') || ''}`);

    // ``svg.`` with nothing after it: the leading glyph is a bare inline
    // SVG carrying no class of its own. (It used to read
    // ``svg.svg-inline--fa fa-file`` — those were Font Awesome's classes,
    // and the icons are hand-drawn inline paths now.) Which glyph it is is
    // asserted separately, via data-icon.
    expect(controls).toEqual([
      'svg.',
      'span.file-tab-label',
      'button.file-tab-view-toggle tooltip-start',
      'button.file-tab-close-btn',
    ]);
    expect(
      container.querySelector('.file-tab > svg').getAttribute('data-icon'),
    ).toBe('file');
  });

  test('the leading status icon is no longer a button', () => {
    const { container } = renderStrip({
      tab: { view: 'diff', kind: 'add' }, onToggleView: vi.fn(),
    });
    const leading = container.querySelector('.file-tab > *');

    expect(leading.tagName).not.toBe('BUTTON');
  });

  test('a diff tab shows the file\'s change kind (the header used to)', () => {
    const { container } = renderStrip({
      tab: { view: 'diff', kind: 'add' }, onToggleView: vi.fn(),
    });

    expect(container.querySelector('.diff-file-row-kind.kind-add')).toBeInTheDocument();
  });

  test('stays a plain icon when no toggle handler is wired', () => {
    const { container } = renderStrip({ tab: { view: 'diff' } });

    expect(container.querySelector('.file-tab-view-toggle')).toBeNull();
    expect(container.querySelector('.file-tab svg')).toBeInTheDocument();
  });
});

// --------------------------------------------------------------------------
// Reveal-on-tree-click + right-click menu
// --------------------------------------------------------------------------

describe('FileTabStrip — the plan board tab', () => {
  // The plan board rides the strip as a tab among the files, but it is a view
  // of the task: its own glyph, and no diff / preview switch.
  test('a board glyph, its name, and nothing to toggle', () => {
    const { container } = render(
      <FileTabStrip
        tabs={[tab({ key: 'plan-queue:T1', absolutePath: 'plan-queue:T1', relativePath: 'T1 Plan board',
          repoId: '', view: 'plan_queue' })]}
        activeKey="plan-queue:T1"
        onSelect={() => {}}
        onClose={() => {}}
        onToggleView={() => {}}
        onToggleMarkdownView={() => {}}
      />,
    );
    const pill = container.querySelector('.file-tab');
    expect(pill).toHaveAttribute('data-tooltip', 'T1 Plan board');
    expect(pill.querySelector('[data-icon="board"]')).not.toBeNull();
    expect(within(pill).getByText('T1 Plan board')).toBeInTheDocument();
    expect(pill.querySelector('.file-tab-view-toggle')).toBeNull();
    expect(within(pill).getByRole('button', { name: 'Close T1 Plan board' })).toBeInTheDocument();
  });
});


describe('FileTabStrip — reveal and context menu', () => {
  const tabs = [
    { key: 'a', relativePath: 'src/app.py', view: 'file' },
    { key: 'b', relativePath: 'src/other.py', view: 'file' },
  ];

  function strip(props = {}) {
    return render(
      <FileTabStrip
        tabs={tabs}
        activeKey="a"
        onSelect={() => {}}
        onClose={() => {}}
        {...props}
      />,
    );
  }

  // Which tabs were scrolled into view, by label, in order.
  function watchReveals() {
    const revealed = [];
    window.HTMLElement.prototype.scrollIntoView = vi.fn(function reveal(options) {
      revealed.push([this.querySelector('.file-tab-label')?.textContent, options]);
    });
    return revealed;
  }

  test('the tab on show is brought into view whenever it changes, and only then', () => {
    const revealed = watchReveals();
    const props = { tabs, onSelect: () => {}, onClose: () => {}, revealRequestId: 1 };
    const { rerender } = render(<FileTabStrip {...props} activeKey="a" />);
    expect(revealed).toEqual([['app.py', { behavior: 'smooth', block: 'nearest' }]]);

    // The same tab on show: a re-render (a poll, a toggle) must not move the
    // strip — the operator may have scrolled it to look at another tab.
    rerender(<FileTabStrip {...props} activeKey="a" tabs={[...tabs]} />);
    expect(revealed).toHaveLength(1);

    rerender(<FileTabStrip {...props} activeKey="b" />);
    expect(revealed.map(([label]) => label)).toEqual(['app.py', 'other.py']);
  });

  test('a file opened from the tree that is already on show is brought back into view', () => {
    const revealed = watchReveals();
    const props = { tabs, activeKey: 'b', onSelect: () => {}, onClose: () => {} };
    const { rerender } = render(<FileTabStrip {...props} revealRequestId={1} />);
    rerender(<FileTabStrip {...props} revealRequestId={2} />);
    expect(revealed.map(([label]) => label)).toEqual(['other.py', 'other.py']);
  });

  test('every kind of tab is brought into view when it is put on show', () => {
    // 2026-11-17: clicking a review loop left its tab scrolled off the strip.
    const revealed = watchReveals();
    const props = {
      tabs, onSelect: () => {}, onClose: () => {}, reviewLoopTabs: [{ taskId: 'UNA-9', tone: 'clean' }],
    };
    const { rerender } = render(<FileTabStrip {...props} activeKey="a" />);
    rerender(<FileTabStrip {...props} activeKey={null} activeReviewLoopTab="UNA-9" />);
    rerender(<FileTabStrip {...props} activeKey={null} activityTab={{ active: true }} />);
    rerender(
      <FileTabStrip {...props} activeKey={null}
        newTaskTab={{ label: 'New task', active: true, dirty: false, groupStart: false }} />,
    );
    expect(revealed.map(([label]) => label)).toEqual(['app.py', 'UNA-9', 'Orchestrator activity', 'New task']);
  });

  test('a browser with no scrollIntoView keeps the strip working', () => {
    delete window.HTMLElement.prototype.scrollIntoView;
    const props = { tabs, onSelect: () => {}, onClose: () => {} };
    const { rerender } = render(<FileTabStrip {...props} activeKey="a" />);
    expect(() => rerender(<FileTabStrip {...props} activeKey="b" />)).not.toThrow();
  });

  test('right-click opens the menu with every action', () => {
    strip({ onCloseAll: vi.fn(), onCloseOthers: vi.fn(), onTogglePin: vi.fn() });
    fireEvent.contextMenu(screen.getByText('app.py'));
    const menu = screen.getByRole('menu');
    for (const label of ['Close', 'Close others', 'Close all', 'Pin tab', 'Copy file name', 'Copy relative path']) {
      expect(within(menu).getByText(label)).toBeInTheDocument();
    }
  });

  test('copies the file name or its path in its repository — the Files tab\'s own copies', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    const original = navigator.clipboard;
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    try {
      render(
        <FileTabStrip
          tabs={[{ key: 'a', repoId: 'client', relativePath: 'src/fields/CustomField.js', view: 'file' }]}
          activeKey="a" onSelect={() => {}} onClose={() => {}}
        />,
      );
      for (const [label, copied] of [['Copy file name', 'CustomField.js'], ['Copy relative path', 'client:src/fields/CustomField.js']]) {
        fireEvent.contextMenu(screen.getByText('CustomField.js', { selector: '.file-tab-label' }));
        await act(async () => { fireEvent.click(within(screen.getByRole('menu')).getByText(label)); });
        expect(writeText).toHaveBeenLastCalledWith(copied);
        expect(screen.queryByRole('menu')).toBeNull();
      }
    } finally {
      Object.defineProperty(navigator, 'clipboard', { value: original, configurable: true });
    }
  });

  test('a view (the plan board) offers no file name or path to copy', () => {
    render(
      <FileTabStrip
        tabs={[{ key: 'plan-queue:T1', absolutePath: 'plan-queue:T1', relativePath: 'T1 Plan board', repoId: '', view: 'plan_queue' }]}
        activeKey="plan-queue:T1" onSelect={() => {}} onClose={() => {}}
      />,
    );
    fireEvent.contextMenu(screen.getByText('T1 Plan board'));
    const menu = screen.getByRole('menu');
    expect(within(menu).queryByText('Copy file name')).toBeNull();
    expect(within(menu).queryByText('Copy relative path')).toBeNull();
    expect(within(menu).getByText('Close')).toBeInTheDocument();
  });

  test('close others is disabled when it is the only tab', () => {
    render(
      <FileTabStrip tabs={[tabs[0]]} activeKey="a" onSelect={() => {}} onClose={() => {}}
        onCloseOthers={vi.fn()} />,
    );
    fireEvent.contextMenu(screen.getByText('app.py'));
    expect(screen.getByText('Close others')).toBeDisabled();
  });

  test('each action fires for the tab that was right-clicked, not the active one', () => {
    const onClose = vi.fn();
    const onCloseOthers = vi.fn();
    const onTogglePin = vi.fn();
    strip({ onClose, onCloseOthers, onTogglePin, onCloseAll: vi.fn() });
    fireEvent.contextMenu(screen.getByText('other.py'));   // the INACTIVE tab
    fireEvent.click(screen.getByText('Close others'));
    expect(onCloseOthers).toHaveBeenCalledWith('b');
  });

  test('a pinned tab offers Unpin', () => {
    render(
      <FileTabStrip
        tabs={[{ ...tabs[0], pinned: true }]}
        activeKey="a" onSelect={() => {}} onClose={() => {}} onTogglePin={vi.fn()}
      />,
    );
    fireEvent.contextMenu(screen.getByText('app.py'));
    expect(screen.getByText('Unpin tab')).toBeInTheDocument();
  });

  test('the menu dismisses on outside click', () => {
    strip({ onCloseAll: vi.fn() });
    fireEvent.contextMenu(screen.getByText('app.py'));
    expect(screen.getByRole('menu')).toBeInTheDocument();
    fireEvent.click(window);
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
  });
});

describe('FileTabStrip — drag to reorder', () => {
  const t = (key, pinned = false) => ({
    key, pinned, repoId: 'client', relativePath: key, absolutePath: `/w/${key}`,
  });

  function renderTabs(tabs, onReorder = vi.fn()) {
    render(
      <FileTabStrip
        tabs={tabs}
        activeKey={tabs[0].key}
        onSelect={() => {}}
        onClose={() => {}}
        onReorder={onReorder}
      />,
    );
    return onReorder;
  }

  const pill = (name) => screen.getByLabelText(`client/${name}`);

  function dragOnto(fromName, toName) {
    const data = new Map();
    const dataTransfer = {
      effectAllowed: '', dropEffect: '',
      setData: (k, v) => data.set(k, v),
      getData: (k) => data.get(k) || '',
    };
    fireEvent.dragStart(pill(fromName), { dataTransfer });
    fireEvent.dragOver(pill(toName), { dataTransfer });
    fireEvent.drop(pill(toName), { dataTransfer });
  }

  test('every tab is draggable', () => {
    renderTabs([t('a'), t('b')]);
    expect(pill('a')).toHaveAttribute('draggable', 'true');
  });

  test('dropping one tab on another reports the reorder', () => {
    const onReorder = renderTabs([t('a'), t('b'), t('c')]);
    dragOnto('a', 'c');
    expect(onReorder).toHaveBeenCalledWith('a', 'c');
  });

  test('an unpinned tab cannot be dropped into the pinned block', () => {
    // Refusing beats silently relocating: a tab that lands somewhere the
    // operator did not drop it reads as a broken drag.
    const onReorder = renderTabs([t('p', true), t('a'), t('b')]);
    dragOnto('a', 'p');
    expect(onReorder).not.toHaveBeenCalled();
  });

  test('a pinned tab cannot be dropped among the unpinned tabs', () => {
    const onReorder = renderTabs([t('p', true), t('a'), t('b')]);
    dragOnto('p', 'b');
    expect(onReorder).not.toHaveBeenCalled();
  });

  test('reordering WITHIN the pinned block is allowed', () => {
    const onReorder = renderTabs([t('p', true), t('q', true), t('a')]);
    dragOnto('q', 'p');
    expect(onReorder).toHaveBeenCalledWith('q', 'p');
  });

  test('the dragged tab is marked so the strip shows what is in flight', () => {
    renderTabs([t('a'), t('b')]);
    const dataTransfer = { effectAllowed: '', dropEffect: '', setData: () => {}, getData: () => '' };
    fireEvent.dragStart(pill('a'), { dataTransfer });
    expect(pill('a').className).toContain('dragging');
  });

  test('a completed drop clears the drag highlight', () => {
    renderTabs([t('a'), t('b')]);
    const dataTransfer = { effectAllowed: '', dropEffect: '', setData: () => {}, getData: () => '' };
    fireEvent.dragStart(pill('a'), { dataTransfer });
    fireEvent.dragOver(pill('b'), { dataTransfer });
    expect(pill('b').className).toContain('drop-target');
    fireEvent.drop(pill('b'), { dataTransfer });
    expect(pill('b').className).not.toContain('drop-target');
    expect(pill('a').className).not.toContain('dragging');
  });

  test('an abandoned drag (dragEnd, no drop) clears the highlight too', () => {
    renderTabs([t('a'), t('b')]);
    const dataTransfer = { effectAllowed: '', dropEffect: '', setData: () => {}, getData: () => '' };
    fireEvent.dragStart(pill('a'), { dataTransfer });
    fireEvent.dragEnd(pill('a'), { dataTransfer });
    expect(pill('a').className).not.toContain('dragging');
  });
});


// The markdown preview ⇄ source switch. It appears only where there is a
// rendered view to switch to: a markdown file, shown as a file (a diff is
// already a source view — rendering it would hide the +/- lines).
describe('FileTabStrip — markdown preview toggle', () => {
  function md(overrides = {}) {
    return tab({
      key: '/wks/T1/plan.md',
      absolutePath: '/wks/T1/plan.md',
      relativePath: 'plan.md',
      repoId: 'task files',
      ...overrides,
    });
  }
  const noop = () => {};

  function renderStrip(t, onToggleMarkdownView = noop) {
    return render(
      <FileTabStrip
        tabs={[t]} activeKey={t.key}
        onSelect={noop} onClose={noop} onToggleView={noop}
        onToggleMarkdownView={onToggleMarkdownView}
      />,
    );
  }

  test('offers the source switch on a previewed task document', () => {
    renderStrip(md());
    expect(screen.getByLabelText('View the plan.md markdown source')).toBeTruthy();
  });

  test('offers the preview switch on a repo markdown file', () => {
    renderStrip(md({ repoId: 'client', relativePath: 'README.md',
      absolutePath: '/wks/T1/client/README.md' }));
    expect(
      screen.getByLabelText('View the rendered preview of README.md'),
    ).toBeTruthy();
  });

  test('is absent on a non-markdown file', () => {
    renderStrip(tab());
    expect(screen.queryByLabelText(/markdown source|rendered preview/)).toBeNull();
  });

  test('is absent while the tab shows a diff', () => {
    renderStrip(md({ view: 'diff' }));
    expect(screen.queryByLabelText(/markdown source|rendered preview/)).toBeNull();
  });

  test('clicking it toggles the tab, without selecting the tab', () => {
    const onToggleMarkdownView = vi.fn();
    const onSelect = vi.fn();
    render(
      <FileTabStrip
        tabs={[md()]} activeKey={md().key}
        onSelect={onSelect} onClose={noop} onToggleView={noop}
        onToggleMarkdownView={onToggleMarkdownView}
      />,
    );
    fireEvent.click(screen.getByLabelText('View the plan.md markdown source'));
    expect(onToggleMarkdownView).toHaveBeenCalledWith('/wks/T1/plan.md');
    expect(onSelect).not.toHaveBeenCalled();
  });

  test('is absent when no handler is wired', () => {
    render(
      <FileTabStrip
        tabs={[md()]} activeKey={md().key}
        onSelect={noop} onClose={noop} onToggleView={noop}
      />,
    );
    expect(screen.queryByLabelText(/markdown source|rendered preview/)).toBeNull();
  });
});


describe('FileTabStrip — review-loop tabs share the strip with file tabs', () => {
  function renderWithLoops(extra = {}) {
    const onSelectReviewLoop = vi.fn();
    const onCloseReviewLoop = vi.fn();
    const result = render(
      <FileTabStrip
        tabs={[tab(), tab({ key: 'client::src/other.py', relativePath: 'src/other.py' })]}
        activeKey="client::src/auth.py"
        onSelect={() => {}}
        onClose={() => {}}
        reviewLoopTabs={[
          { taskId: 'UNA-1', tone: 'running' },
          { taskId: 'UNA-2', tone: 'good' },
        ]}
        activeReviewLoopTab=""
        onSelectReviewLoop={onSelectReviewLoop}
        onCloseReviewLoop={onCloseReviewLoop}
        {...extra}
      />,
    );
    return { ...result, onSelectReviewLoop, onCloseReviewLoop };
  }

  test('file tabs and loop tabs are both in the one strip, loops last', () => {
    const { container } = renderWithLoops();
    const all = [...container.querySelectorAll('.file-tab')];
    expect(all).toHaveLength(4);
    const loops = all.filter((el) => el.classList.contains('is-review-loop'));
    expect(loops.map((el) => el.dataset.reviewLoopTask)).toEqual(['UNA-1', 'UNA-2']);
    // The loop group follows the file tabs and the first of it draws a divider.
    expect(all[2]).toHaveClass('is-review-loop');
    expect(all[2]).toHaveClass('is-group-start');
    expect(all[3]).not.toHaveClass('is-group-start');
    // Each loop tab carries the loop glyph, tinted by its state.
    expect(loops[0].querySelector('.file-tab-loop-icon.is-running [data-icon="loop"]')).not.toBeNull();
    expect(loops[1].querySelector('.file-tab-loop-icon.is-good')).not.toBeNull();
  });

  test('the active loop tab is marked, and no file tab is active meanwhile', () => {
    const { container } = renderWithLoops({ activeReviewLoopTab: 'UNA-2', activeKey: null });
    const active = [...container.querySelectorAll('.file-tab.active')];
    expect(active).toHaveLength(1);
    expect(active[0].dataset.reviewLoopTask).toBe('UNA-2');
  });

  test('selecting and closing a loop tab report its task', () => {
    const { onSelectReviewLoop, onCloseReviewLoop } = renderWithLoops();
    fireEvent.click(screen.getByText('UNA-1'));
    expect(onSelectReviewLoop).toHaveBeenCalledWith('UNA-1');
    fireEvent.click(screen.getByRole('button', { name: 'Close the UNA-2 review loop tab' }));
    expect(onCloseReviewLoop).toHaveBeenCalledWith('UNA-2');
  });

  test('a file opened from a loop tab sits right after it, not with the files before it', () => {
    const { container } = renderWithLoops({
      tabs: [
        tab(),
        tab({ key: 'client::src/from-loop.py', relativePath: 'src/from-loop.py', after: 'loop:UNA-1' }),
        tab({ key: 'client::src/other.py', relativePath: 'src/other.py' }),
      ],
    });
    const all = [...container.querySelectorAll('.file-tab')];
    expect(all.map((el) => el.dataset.reviewLoopTask || el.dataset.tooltip)).toEqual([
      'client/src/auth.py', 'client/src/other.py', 'UNA-1', 'client/src/from-loop.py', 'UNA-2',
    ]);
    // A divider before each loop that comes right after a file — not between a
    // loop and the file opened from it.
    expect(all[2]).toHaveClass('is-group-start');
    expect(all[3]).not.toHaveClass('is-group-start');
    expect(all[4]).toHaveClass('is-group-start');
  });

  test('a loop tab leading the strip draws no divider', () => {
    const { container } = render(
      <FileTabStrip
        tabs={[]} activeKey={null} onSelect={() => {}} onClose={() => {}}
        reviewLoopTabs={[{ taskId: 'UNA-1', tone: 'running' }]}
      />,
    );
    expect(container.querySelector('.file-tab.is-review-loop')).not.toHaveClass('is-group-start');
  });
});


describe('FileTabStrip — the "New task" draft tab', () => {
  const draftTab = (overrides = {}) => ({
    label: 'New task', dirty: false, active: false, groupStart: false, ...overrides,
  });

  function renderWithDraft(props = {}) {
    const onSelectNewTask = vi.fn();
    const onCloseNewTask = vi.fn();
    const view = render(
      <FileTabStrip
        tabs={[]} activeKey={null} onSelect={() => {}} onClose={() => {}}
        newTaskTab={draftTab()} onSelectNewTask={onSelectNewTask} onCloseNewTask={onCloseNewTask}
        {...props}
      />,
    );
    return { onSelectNewTask, onCloseNewTask, ...view };
  }

  test('the draft alone keeps the strip on screen, with a pencil and no dot', () => {
    const { container } = renderWithDraft();
    const tab = container.querySelector('.file-tab.is-new-task');
    expect(tab).not.toBeNull();
    expect(tab.querySelector('.file-tab-new-task-icon [data-icon="edit"]')).not.toBeNull();
    expect(tab.querySelector('.file-tab-new-task-dot')).toBeNull();
    expect(tab).not.toHaveClass('is-group-start');
  });

  test('it shows the title, a dot while unsaved, and comes last', () => {
    const { container } = renderWithDraft({
      reviewLoopTabs: [{ taskId: 'UNA-1', tone: 'running' }],
      newTaskTab: draftTab({ label: 'Add retry', dirty: true, active: true, groupStart: true }),
    });
    const all = [...container.querySelectorAll('.file-tab')];
    expect(all[all.length - 1]).toHaveClass('is-new-task', 'active', 'is-group-start');
    expect(screen.getByText('Add retry')).toBeInTheDocument();
    expect(container.querySelector('.file-tab-new-task-dot')).not.toBeNull();
  });

  test('clicking it selects it', () => {
    const { onSelectNewTask } = renderWithDraft();
    fireEvent.click(screen.getByText('New task'));
    expect(onSelectNewTask).toHaveBeenCalledTimes(1);
  });

  test('closing an empty draft does not ask', () => {
    const confirm = vi.spyOn(window, 'confirm');
    const { onCloseNewTask, onSelectNewTask } = renderWithDraft();
    fireEvent.click(screen.getByRole('button', { name: 'Close the new task' }));
    expect(confirm).not.toHaveBeenCalled();
    expect(onCloseNewTask).toHaveBeenCalledTimes(1);
    expect(onSelectNewTask).not.toHaveBeenCalled();
    confirm.mockRestore();
  });

  test('closing a written draft asks first, and "cancel" keeps it', () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true);
    const { onCloseNewTask } = renderWithDraft({ newTaskTab: draftTab({ dirty: true }) });
    const close = screen.getByRole('button', { name: 'Close the new task' });
    fireEvent.click(close);
    expect(onCloseNewTask).not.toHaveBeenCalled();
    fireEvent.click(close);
    expect(onCloseNewTask).toHaveBeenCalledTimes(1);
    expect(confirm).toHaveBeenCalledTimes(2);
    confirm.mockRestore();
  });
});


describe('a review loop tab names its task', () => {
  // "we need to know what it's related to": its tab only said "Review loop —
  // UNA-3462". Hovered, it shows the tasks menu row's own card.
  const session = {
    task_id: 'UNA-3462', task_summary: 'Remove search history and relationship history',
    branch_name: 'UNA-3462', repository_ids: ['ob-love-admin-backend'], status: 'active',
  };
  const strip = (taskCardFor) => render(
    <FileTabStrip
      tabs={[]}
      activeKey={null}
      onSelect={() => {}}
      onClose={() => {}}
      reviewLoopTabs={[{ taskId: 'UNA-3462', tone: 'clean' }]}
      taskCardFor={taskCardFor}
    />,
  );

  test('hovering shows the task card, captioned, below the tab', () => {
    vi.useFakeTimers();
    try {
      strip((taskId) => (taskId === 'UNA-3462' ? taskTooltipModelFor(session, null, false, 'Review loop of') : null));
      const loopTab = document.querySelector('[data-review-loop-task="UNA-3462"]');
      expect(loopTab.getAttribute('title')).toBeNull(); // the card, not a native title on top of it
      render(<TooltipLayer />);
      fireEvent.mouseEnter(loopTab);
      act(() => { vi.advanceTimersByTime(400); });
      const card = document.querySelector('.tab-tooltip');
      expect(card).not.toBeNull();
      expect(card.textContent).toContain('Review loop of');
      expect(card.textContent).toContain('UNA-3462');
      expect(card.textContent).toContain('Remove search history and relationship history');
      expect(card.textContent).toContain('ob-love-admin-backend');
      fireEvent.mouseLeave(loopTab);
      expect(document.querySelector('.tab-tooltip')).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  test('a task not in the list keeps the plain tooltip', () => {
    strip(() => null);
    const loopTab = document.querySelector('[data-review-loop-task="UNA-3462"]');
    expect(loopTab.getAttribute('data-tooltip')).toBe('Review loop — UNA-3462');
  });
});


describe('FileTabStrip — the centre\'s maximize toggle', () => {
  beforeEach(() => {
    try { localStorage.clear(); } catch (_) { /* jsdom */ }
    _resetMaximizedPanePref();
  });

  const props = {
    tabs: [{ key: 'a', relativePath: 'src/app.py', view: 'file' }],
    activeKey: 'a', onSelect: () => {}, onClose: () => {},
  };

  test('sits at the end of the strip, outside the part that scrolls', () => {
    const { container } = render(<FileTabStrip {...props} />);
    const button = screen.getByRole('button', { name: 'Maximize file view' });
    expect(button).toHaveAttribute('aria-pressed', 'false');
    expect(container.querySelector('.file-tab-strip').contains(button)).toBe(false);
    expect(container.querySelector('.file-tab-bar').contains(button)).toBe(true);
  });

  test('maximizes the centre, and the same button restores', async () => {
    render(<FileTabStrip {...props} />);
    fireEvent.click(screen.getByRole('button', { name: 'Maximize file view' }));
    expect(readMaximizedPane()).toBe(MAXIMIZED_PANE.CENTER);
    fireEvent.click(await screen.findByRole('button', { name: 'Restore panes' }));
    expect(readMaximizedPane()).toBe(MAXIMIZED_PANE.NONE);
  });

  test('closing the last tab while maximized keeps the way back on screen', () => {
    writeMaximizedPane(MAXIMIZED_PANE.CENTER);
    render(<FileTabStrip tabs={[]} activeKey={null} onSelect={() => {}} onClose={() => {}} />);
    expect(screen.getByRole('button', { name: 'Restore panes' })).toHaveAttribute('aria-pressed', 'true');
  });

  test('no tabs and nothing maximized: no bar at all', () => {
    const { container } = render(
      <FileTabStrip tabs={[]} activeKey={null} onSelect={() => {}} onClose={() => {}} />,
    );
    expect(container.querySelector('.file-tab-bar')).toBeNull();
  });
});
