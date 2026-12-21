export function openLocalSocket(path) {
  const endpoint = new URL(path, window.location.href);
  endpoint.protocol = endpoint.protocol === 'https:' ? 'wss:' : 'ws:';
  return new WebSocket(endpoint.href);
}
