export function connectGroupWs(code, { onMessage, onStatus, onReconnect } = {}) {
  let ws = null;
  let closedByUser = false;
  let retryMs = 1000;
  let hasConnectedOnce = false;
  let pingTimer = null;
  let offlineBannerTimer = null;
  let retryTimer = null;

  function clearTimers() {
    if (pingTimer) {
      clearInterval(pingTimer);
      pingTimer = null;
    }
    if (retryTimer) {
      clearTimeout(retryTimer);
      retryTimer = null;
    }
  }

  function clearOfflineTimer() {
    if (offlineBannerTimer) {
      clearTimeout(offlineBannerTimer);
      offlineBannerTimer = null;
    }
  }

  function scheduleOfflineBanner() {
    if (offlineBannerTimer || closedByUser) return;
    // Wait 3s before showing the red banner so quick reconnects never flash it
    offlineBannerTimer = setTimeout(() => {
      offlineBannerTimer = null;
      if (!closedByUser && (!ws || ws.readyState !== WebSocket.OPEN)) {
        onStatus?.(false);
      }
    }, 3000);
  }

  function onBeforeUnload() {
    closedByUser = true;
    clearOfflineTimer();
    clearTimers();
    if (ws) ws.close();
  }

  window.addEventListener('beforeunload', onBeforeUnload);

  function connect() {
    if (closedByUser) return;
    clearTimers();
    const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    ws = new WebSocket(`${proto}//${window.location.host}/ws/groups/${code}/`);

    ws.onopen = () => {
      retryMs = 1000;
      clearOfflineTimer();
      onStatus?.(true);
      if (hasConnectedOnce) onReconnect?.();
      hasConnectedOnce = true;

      // Heartbeat every 25s to keep Nginx/NAT connections alive
      pingTimer = setInterval(() => {
        if (ws && ws.readyState === WebSocket.OPEN) {
          try {
            ws.send(JSON.stringify({ type: 'ping' }));
          } catch {
            // ignore
          }
        }
      }, 25000);
    };

    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.type === 'pong') return;
        onMessage?.(msg);
      } catch {
        // ignore malformed frames
      }
    };

    ws.onclose = () => {
      if (pingTimer) {
        clearInterval(pingTimer);
        pingTimer = null;
      }
      if (!closedByUser) {
        scheduleOfflineBanner();
        retryTimer = setTimeout(connect, retryMs);
        retryMs = Math.min(retryMs * 2, 10000);
      }
    };
  }

  connect();
  return () => {
    closedByUser = true;
    window.removeEventListener('beforeunload', onBeforeUnload);
    clearOfflineTimer();
    clearTimers();
    if (ws) ws.close();
  };
}
