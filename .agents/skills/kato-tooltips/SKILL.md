---
name: kato-tooltips
description: Add, update or audit hover and keyboard help in Kato’s planning UI. Use for new toolbar actions, disabled reasons, settings hints, shortcuts, task previews and other tooltips.
---

# Kato tooltips

Work under `webserver/ui/src`. Search for the control and its existing label, reason or result formatter first. Reuse the same state that drives the action. Put the hint on the smallest relevant element, especially inside a task row or file tab.

## Choose the content

- Set `data-tooltip` to plain text. Give icon buttons a short, accessible `aria-label`. The card reuses it as the heading and picks up a direct child Kato icon. A short hint alone renders compactly.
- Use `data-tip-title` to identify a specific file, repository or setting. Use `data-tip-label` and `data-tip-value` together for a highlighted fact. Reuse `gitActionTooltip` for Git action times and `FieldInfoTip` for settings. Never show a secret value.
- For a shortcut the action supports, include it in parentheses, such as `Next match (Enter)`. The shared model renders the keycap.
- Keep unavailable actions visible and disabled. Explain the concrete reason and what makes the action available. The card adds the unavailable badge.

```jsx
const hint = blockedReason || 'Scroll to the newest reply.';
const disabled = Boolean(blockedReason);
return (
  <button aria-label="Scroll to latest" data-tooltip={hint} disabled={disabled} onClick={scrollToLatest}>
    <Icon name="arrow-down" />
  </button>
);
```

## Keep one renderer

`TooltipLayer` is mounted once. `utils/tooltipController.js` owns hover, focus and dismissal. `utils/tooltipModel.js` builds plain cards and `utils/hoverCardPlacement.js` handles the viewport. Use `tooltip-above`, `tooltip-start` or `tooltip-end` only when the default placement needs a preference.

For a live multi-row card, follow `components/reviewLoop/ReviewLoopChip.jsx`. Register the trigger with `useHoverCard`, build the model in a helper and render `TabTooltip` while active. Reuse `taskTooltipModelFor` for task previews. Keep all visual changes in the shared `.tab-tooltip` rules in `styles/app.scss` with existing tokens. Avoid native title hints, custom timers, extra portals and CSS-generated bubbles. Keep iframe titles for accessibility. Interactive actions belong in a menu or dialog.

## Verify

Test the real trigger with `TooltipLayer` mounted. Check mouse and keyboard activation, Escape, nested controls, disabled reasons and long values near a viewport edge. Check that exactly one card appears and the existing accessible description survives dismissal.

From `webserver/ui` run the affected tests, `npm run build`, `node --test src/components/TooltipClassCss.test.js src/utils/hoverCardPlacement.test.js`, `npm run test:vitest -- TooltipLayer.test.jsx` and `npm run dedup`. Follow the repository's full test instructions.
