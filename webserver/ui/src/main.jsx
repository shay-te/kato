import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import App from './App.jsx';
import TooltipLayer from './components/TooltipLayer.jsx';
import { installTauriExternalLinks } from './utils/tauriLinks.js';
import { removeLegacyTreeCache } from './utils/legacyTreeCacheCleanup.js';

function bootstrap() {
  // Desktop shell only: route external links to the system browser (no-op in
  // a normal browser). Installed before render so it catches every link.
  installTauriExternalLinks();
  // The file tree used to be copied into this browser's storage; the server
  // caches it now. Fire-and-forget: it never blocks or fails the render.
  removeLegacyTreeCache();
  const mountPoint = document.getElementById('root');
  if (!mountPoint) {
    return;
  }
  createRoot(mountPoint).render(
    <StrictMode>
      <App />
      <TooltipLayer />
    </StrictMode>,
  );
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', bootstrap, { once: true });
} else {
  bootstrap();
}
