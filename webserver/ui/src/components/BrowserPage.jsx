import { useEffect, useRef, useState } from 'react';
import { browserAddress } from './browserTabs.js';
import { needsLocalBrowser } from './localBrowser.js';
import { useLocalBrowser } from '../hooks/useLocalBrowser.js';
import Icon from './Icon.jsx';

function NavigationButton({ label, icon, reason, onClick }) {
  const hint = reason || label;
  return (
    <button type="button" className="session-action" aria-label={label} data-tooltip={hint}
      disabled={!!reason} onClick={onClick}><Icon name={icon} /></button>
  );
}

export default function BrowserPage({ tab, active, navigate }) {
  const address = tab.entries[tab.index];
  const initialUrl = address?.href || '';
  const input = useRef(null);
  const [error, setError] = useState('');
  const [revision, setRevision] = useState(0);
  const local = needsLocalBrowser(address);
  const session = useLocalBrowser(local ? initialUrl : '', revision);
  const history = local && session.location;
  const url = history?.url || initialUrl;
  useEffect(() => {
    if (active && !url) { input.current.focus(); }
  }, [active, url]);

  function load(destination) {
    setError('');
    if (!destination && local && !session.error) {
      input.current.value = url;
      session.send({ type: 'reload' });
      return;
    }
    setRevision((value) => { return value + 1; });
    if (destination) { navigate(destination); }
    else { input.current.value = url; }
  }
  function submit(event) {
    event.preventDefault();
    const next = browserAddress(input.current.value);
    if (!next) {
      setError('Enter an HTTP or HTTPS address outside Kato, without a username or password.');
      return;
    }
    input.current.value = next.href;
    load(next.href === url ? null : next);
  }

  function back() {
    if (history?.back) { session.send({ type: 'back' }); }
    else { load(-1); }
  }
  function forward() {
    if (history?.forward) { session.send({ type: 'forward' }); }
    else { load(1); }
  }
  const noBack = !history?.back && tab.index < 1 && 'There is no previous page to go back to.';
  const noForward = !history?.forward && tab.index === tab.entries.length - 1 && 'Forward is available after going back.';
  const noReload = !url && 'Enter an address before reloading the page.';
  const external = url ? (
    <a className="session-action" href={url} target="_blank" rel="noopener noreferrer"
      aria-label="Open externally" data-tooltip="Open this address externally if the site blocks embedding">
      <Icon name="external-link" />
    </a>
  ) : (
    <NavigationButton label="Open externally" icon="external-link"
      reason="Enter an address to open it in your default browser." />
  );
  const warning = error && <div className="browser-error" role="alert">{error}</div>;
  let content;
  if (local) {
    content = <LocalViewport key={revision} session={session} />;
  } else if (url) {
    content = (
      <iframe key={revision} title={`Browser preview of ${address.host}`} src={url}
        sandbox="allow-forms allow-scripts allow-same-origin" referrerPolicy="no-referrer" />
    );
  } else {
    content = (
      <div className="browser-empty">
        <Icon name="globe" />
        <strong>Browser</strong>
        <span>Enter a web address or open a local file with the folder button.</span>
        <span>Drop a PDF, README or HTML report here to preview it.</span>
        <span>Use the &gt;_ button to open a terminal in this task’s folder.</span>
      </div>
    );
  }
  return (
    <section className="browser-page" hidden={!active}>
      <form className="browser-address" onSubmit={submit}>
        <NavigationButton label="Back" icon="chevron-left" reason={noBack} onClick={back} />
        <NavigationButton label="Forward" icon="chevron-right" reason={noForward} onClick={forward} />
        <NavigationButton label="Reload" icon="refresh" reason={noReload} onClick={() => load(null)} />
        <input key={url} ref={input} defaultValue={url} placeholder="localhost:3000 or https://…"
          aria-label="Browser address" autoComplete="off" spellCheck={false} inputMode="url"
          onFocus={(event) => event.target.select()} onChange={() => setError('')} />
        <button type="submit" className="session-action" aria-label="Go" data-tooltip="Open address">
          <Icon name="arrow-up" />
        </button>
        {external}
      </form>
      {warning}
      {content}
    </section>
  );
}

function LocalViewport({ session }) {
  const message = session.error || 'Starting a private local Chrome session…';
  const status = (!session.ready || session.error) && (
    <div className="browser-empty" role="status"><Icon name="globe" />{message}</div>
  );
  const down = (event) => { session.pointer(event, 'down'); };
  const move = (event) => { session.pointer(event, 'move'); };
  const up = (event) => { session.pointer(event, 'up'); };
  return (
    <div className="browser-local">
      <img ref={session.image} tabIndex={0} draggable={false} alt="Interactive local Chrome session"
        onPointerDown={down} onPointerMove={move} onPointerUp={up}
        onKeyDown={session.keyDown} onPaste={session.paste} />
      {status}
    </div>
  );
}
