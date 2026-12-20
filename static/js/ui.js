const GROUP_TZ = 'Asia/Kolkata';

export function formatTime12h(value, timeZone = GROUP_TZ) {
  if (!value) return '';
  const bare = /^(\d{1,2}):(\d{2})(?::\d{2})?$/.exec(String(value).trim());
  if (bare) {
    let h = Number(bare[1]);
    const m = bare[2];
    const ampm = h >= 12 ? 'PM' : 'AM';
    h = h % 12 || 12;
    return `${h}:${m} ${ampm}`;
  }
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return String(value);
  return new Intl.DateTimeFormat('en-US', {
    hour: 'numeric',
    minute: '2-digit',
    hour12: true,
    timeZone,
  }).format(d);
}

export function formatRelativeDeadline(isoString, nowMs = Date.now()) {
  const target = new Date(isoString).getTime();
  if (Number.isNaN(target)) return '';
  const diffMin = Math.round((target - nowMs) / 60000);
  if (diffMin <= 0) return 'closing now';
  if (diffMin < 60) return `closes in ${diffMin} min`;
  const hrs = Math.floor(diffMin / 60);
  const mins = diffMin % 60;
  if (hrs < 6) return mins > 0 ? `closes in ${hrs}h ${mins}m` : `closes in ${hrs}h`;
  return `closes at ${formatTime12h(isoString)}`;
}

export function readPageState(id = 'page-state') {
  const el = document.getElementById(id);
  if (!el) return {};
  try {
    return JSON.parse(el.textContent || '{}');
  } catch {
    return {};
  }
}

export async function copyText(text) {
  await navigator.clipboard.writeText(text);
}

export function pushToast(message, type = 'info', opts = {}) {
  window.dispatchEvent(new CustomEvent('chai:toast', { detail: { message, type, ...opts } }));
}

export function openConfirm({ title, description, confirmLabel = 'Confirm', destructive = false }) {
  return new Promise((resolve) => {
    window.dispatchEvent(
      new CustomEvent('chai:confirm', {
        detail: { title, description, confirmLabel, destructive, resolve },
      })
    );
  });
}

export function registerGlobalUI(Alpine) {
  Alpine.data('toastManager', () => ({
    toasts: [],
    init() {
      window.addEventListener('chai:toast', (e) => {
        const id = Date.now() + Math.random();
        this.toasts.push({ id, ...e.detail });
        setTimeout(() => {
          this.toasts = this.toasts.filter((t) => t.id !== id);
        }, 4500);
      });
    },
    runAction(t) {
      if (t.onAction) t.onAction();
      this.toasts = this.toasts.filter((x) => x.id !== t.id);
    },
  }));

  Alpine.data('confirmManager', () => ({
    open: false,
    title: '',
    description: '',
    confirmLabel: 'Confirm',
    destructive: false,
    _resolve: null,
    init() {
      window.addEventListener('chai:confirm', (e) => {
        this.title = e.detail.title || '';
        this.description = e.detail.description || '';
        this.confirmLabel = e.detail.confirmLabel || 'Confirm';
        this.destructive = Boolean(e.detail.destructive);
        this._resolve = e.detail.resolve;
        this.open = true;
        this.$nextTick(() => this.$refs.cancelBtn?.focus());
      });
    },
    cancel() {
      this.open = false;
      this._resolve?.(false);
    },
    confirm() {
      this.open = false;
      this._resolve?.(true);
    },
  }));

  Alpine.data('headerControls', () => ({
    menuOpen: false,
    theme: localStorage.getItem('chairound_theme') || 'system',
    online: navigator.onLine,
    init() {
      this.applyTheme();
      window.addEventListener('online', () => (this.online = true));
      window.addEventListener('offline', () => (this.online = false));
      const mq = window.matchMedia('(prefers-color-scheme: dark)');
      mq.addEventListener('change', () => {
        if (this.theme === 'system') this.applyTheme();
      });
    },
    setTheme(val) {
      this.theme = val;
      localStorage.setItem('chairound_theme', val);
      this.applyTheme();
    },
    applyTheme() {
      const dark =
        this.theme === 'dark' ||
        (this.theme === 'system' && window.matchMedia('(prefers-color-scheme: dark)').matches);
      document.documentElement.classList.toggle('dark', dark);
    },
  }));
}
