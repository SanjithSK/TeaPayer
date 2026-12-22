export function connectGroupWs(code, { onMessage, onStatus, onReconnect } = {}) {
  let ws = null;
  let closedByUser = false;
  let retryMs = 1000;
  let hasConnectedOnce = false;

  function connect() {
    if (closedByUser) return;
    const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    ws = new WebSocket(`${proto}//${window.location.host}/ws/groups/${code}/`);

    ws.onopen = () => {
      retryMs = 1000;
      onStatus?.(true);
      if (hasConnectedOnce) onReconnect?.();
      hasConnectedOnce = true;
    };

    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        onMessage?.(msg);
      } catch {
        // ignore malformed frames
      }
    };

    ws.onclose = () => {
      onStatus?.(false);
      if (!closedByUser) {
        setTimeout(connect, retryMs);
        retryMs = Math.min(retryMs * 2, 20000);
      }
    };
  }

  connect();
  return () => {
    closedByUser = true;
    if (ws) ws.close();
  };
}
