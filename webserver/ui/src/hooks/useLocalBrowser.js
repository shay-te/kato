import { useEffect, useRef, useState } from 'react';
import { browserAddress } from '../components/browserTabs.js';
import { browserKey, browserPoint, openLocalBrowser } from '../components/localBrowser.js';

export function useLocalBrowser(url, revision) {
  const image = useRef(null);
  const session = useRef(null);
  const [location, setLocation] = useState(null);
  const [error, setError] = useState('');
  const [ready, setReady] = useState(false);

  useEffect(() => {
    setReady(false);
    setError('');
    setLocation(null);
    if (!url) { return undefined; }
    function reportLocation(message) {
      if (browserAddress(message.url)) { setLocation(message); }
    }
    session.current = openLocalBrowser(image.current, url, reportLocation, () => { setReady(true); }, setError);
    return () => {
      session.current.close();
      session.current = null;
    };
  }, [url, revision]);

  function send(event) { session.current?.send(event); }
  function pointer(event, type) {
    if (event.button > 0) { return; }
    if (type === 'down') {
      image.current.focus();
      image.current.setPointerCapture(event.pointerId);
    }
    send(browserPoint(image.current, event, type));
  }
  function keyDown(event) {
    const command = browserKey(event);
    if (command) {
      event.preventDefault();
      send(command);
    }
  }
  function paste(event) {
    event.preventDefault();
    send({ type: 'text', text: event.clipboardData.getData('text/plain') });
  }
  return { location, ready, error, image, send, pointer, keyDown, paste };
}
