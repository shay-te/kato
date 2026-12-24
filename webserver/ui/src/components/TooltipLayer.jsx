import { useEffect, useState } from 'react';
import { watchTooltips } from '../utils/tooltipController.js';
import { tooltipModel, tooltipPlacement } from '../utils/tooltipModel.js';
import TabTooltip from './TabTooltip.jsx';

export default function TooltipLayer() {
  const [anchor, setAnchor] = useState(null);
  useEffect(() => { return watchTooltips(setAnchor); }, []);
  if (!anchor) { return null; }
  const model = tooltipModel(anchor.node, anchor.text);
  const position = tooltipPlacement(anchor.node);
  return <TabTooltip anchor={anchor} model={model} {...position} />;
}
