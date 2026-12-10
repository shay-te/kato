import { useEffect } from 'react';
import { useHoverCard } from '../hooks/useHoverCard.js';
import { useSourceUpdate } from '../hooks/useSourceUpdate.js';
import { toastResult } from '../stores/toastStore.js';
import { BusyIcon } from './Icon.jsx';
import { AnchoredTooltip } from './TabTooltip.jsx';
import { formatUpdateSourceResult } from './sessionHeaderFormatters.js';

// Update source for ONE repository, from its header in the Changes tab: push
// it, then switch only its source checkout to the task's branch. The header's
// Update source moves every repository, and an operator verifying "a small
// client change" did not want the backend's checkout to move while Docker was
// building from it.
//
// The task's one git slot (``gitActionKey(task, 'update-source')``), so it and
// the header's button never run at once; the same sticky per-repo toast.
export default function RepoUpdateSourceButton({ taskId, repoId, heading, loading = false }) {
  const { updating, stopping, stopLabel, stopHelp, run, stop } = useSourceUpdate(taskId, {
    repositoryId: repoId,
    onDone: (result) => toastResult(formatUpdateSourceResult(result), { defaultMs: 0 }),
  });
  const { ref, anchorRect, open, close } = useHoverCard();
  const updateTooltip = updating ? stopHelp : `Update source — only ${heading}`;
  const tooltipText = loading ? 'Update source is available once the repository finishes loading.' : updateTooltip;
  const tooltip = anchorRect
    ? <AnchoredTooltip anchorRect={anchorRect} placement="below">{tooltipText}</AnchoredTooltip>
    : null;
  const label = updating ? stopLabel : `Update the ${heading} source only`;
  const icon = updating ? 'stop' : 'refresh';
  const disabled = loading || stopping;
  const action = updating ? stop : run;

  useEffect(() => {
    if (!anchorRect) { return; }
    window.addEventListener('scroll', close, true);
    window.addEventListener('resize', close);
    return () => {
      window.removeEventListener('scroll', close, true);
      window.removeEventListener('resize', close);
    };
  }, [anchorRect, close]);

  function handleFocus(event) {
    if (event.currentTarget.matches(':focus-visible')) { open(); }
  }

  function handleClick(event) {
    event.stopPropagation();
    close();
    action();
  }

  return (
    <span className="files-tab-repo-update-source" ref={ref} onMouseEnter={open} onMouseLeave={close}>
      <button
        type="button"
        className="files-tab-repo-update-source-btn"
        onFocus={handleFocus}
        onBlur={close}
        onClick={handleClick}
        disabled={disabled}
        aria-label={label}
      >
        <BusyIcon busy={stopping} idle={icon} />
      </button>
      {tooltip}
    </span>
  );
}
