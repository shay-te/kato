import { useEffect, useRef, useState } from 'react';
import { Terminal } from '@xterm/xterm';
import { FitAddon } from '@xterm/addon-fit';
import '@xterm/xterm/css/xterm.css';
import { connectTerminal } from './taskTerminal.js';

export default function TerminalPage({ taskId, active, loading }) {
  const host = useRef(null);
  const session = useRef(null);
  const [status, setStatus] = useState(null);
  useEffect(() => {
    const element = host.current;
    const style = getComputedStyle(element);
    const terminal = new Terminal({
      cursorBlink: true,
      scrollback: 5000,
      fontSize: Number.parseFloat(style.fontSize),
      fontFamily: style.fontFamily,
    });
    const fit = new FitAddon();
    terminal.loadAddon(fit);
    terminal.open(element);
    function adjust() {
      if (element.clientWidth && element.clientHeight) { fit.fit(); }
    }
    adjust();
    const observer = new ResizeObserver(adjust);
    observer.observe(element);
    const disconnect = connectTerminal(taskId, terminal, setStatus);
    session.current = terminal;
    return () => {
      session.current = null;
      observer.disconnect();
      disconnect();
      terminal.dispose();
    };
  }, [taskId]);
  useEffect(() => {
    if (active) { session.current.focus(); }
  }, [active]);
  const message = status && <div className="terminal-status" role="status">{status}</div>;
  const notice = status === null ? loading : message;
  function keepKeys(event) { event.stopPropagation(); }
  return (
    <section className="browser-page terminal-page" hidden={!active} aria-label={`Terminal for ${taskId}`}
      onKeyDown={keepKeys}>
      <div className="terminal-host" ref={host} />
      {notice}
    </section>
  );
}
