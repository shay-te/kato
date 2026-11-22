import { cx } from '../../utils/cx.js';
import { useNowSeconds } from '../../hooks/useNowSeconds.js';
import { useHoverCard } from '../../hooks/useHoverCard.js';
import { useReviewerModelChoice } from '../../hooks/useReviewerModelChoice.js';
import Icon from '../Icon.jsx';
import TabTooltip from '../TabTooltip.jsx';
import { reviewerModelName, reviewLoopCard, reviewLoopChip } from './reviewLoopHelpers.js';
import { reviewLoopView } from './reviewLoopViewStore.js';

// "Review loop · 2/5 · fixing · 4m 12s" beside the task title — where the loop
// is RIGHT NOW, at a glance. Click opens the view with every round.
//
// It sits in the title area, not among the header actions: the title already
// truncates, so the chip takes its room from there and the action buttons
// never move when a loop starts or ends.
//
// A finished loop's outcome ("clean", "stuck", …) STAYS: it is how the task's
// last loop ended, seen or not. It used to go once the view had been opened,
// so one task showed "clean" and the next showed nothing ("why do some tasks
// show it and some don't?"). "Not looked at yet" is the button's dot.
//
// Hovered, it shows the last run in the shared hover card (TabTooltip, the
// tasks menu's): rounds, what the last review found, when it ended, how long
// it took, the model, the checks.
export default function ReviewLoopChip({ loop = null, taskId = '' }) {
  const now = useNowSeconds(loop?.status === 'running');
  const hover = useHoverCard();
  const chip = reviewLoopChip(loop, now);
  if (!chip) { return null; }
  return (
    <button
      ref={hover.ref}
      type="button"
      className={cx('review-loop-chip', `is-${chip.tone}`)}
      aria-label={`Review loop: ${chip.text}. Open the review loop.`}
      onClick={() => { hover.close(); reviewLoopView.open(taskId); }}
      onMouseEnter={hover.open}
      onMouseLeave={hover.close}
      onFocus={hover.open}
      onBlur={hover.close}
    >
      <Icon name="loop" />
      <span className="review-loop-chip-name">Review loop</span>
      <span className="review-loop-chip-text">{chip.text}</span>
      {hover.anchorRect && <ReviewLoopChipCard loop={loop} now={now} anchorRect={hover.anchorRect} />}
    </button>
  );
}

// Mounted only while the card shows, so the model list is asked for on hover.
function ReviewLoopChipCard({ loop, now, anchorRect }) {
  const modelName = reviewerModelName(loop.model, useReviewerModelChoice());
  return <TabTooltip anchorRect={anchorRect} model={reviewLoopCard(loop, now, { modelName })} placement="below" />;
}
