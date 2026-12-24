import { useCallback, useRef, useState } from 'react';
import { registerHoverCard } from '../utils/tooltipController.js';

// Rich cards keep their live React data local. The shared controller decides
// which trigger is active, including buttons nested inside a task row.
export function useHoverCard() {
  const [anchor, setAnchor] = useState(null);
  const unregister = useRef(null);
  const ref = useCallback((node) => {
    unregister.current?.();
    unregister.current = node && registerHoverCard(node, setAnchor);
  }, []);
  return { ref, anchor };
}
