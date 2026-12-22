import { apiFetch, ApiError } from '../api.js';
import { readPageState, pushToast, openConfirm, formatTime12h } from '../ui.js';

document.addEventListener('alpine:init', () => {
  window.Alpine.data('schedulesPage', () => {
    const init = readPageState();
    return {
      code: init.code,
      rotationScope: init.rotation_scope || 'shared',
      schedules: init.schedules || [],
      shops: init.shops || [],
      name: '',
      openTime: '15:15',
      autoCloseMinutes: 60,
      shopId: '',
      formError: '',
      busy: false,
      fmt12: (t) => formatTime12h(t),
      get computedClose12() {
        const m = /^(\d{1,2}):(\d{2})$/.exec(this.openTime || '');
        if (!m) return '';
        const mins = Math.max(15, Math.min(240, Number(this.autoCloseMinutes || 60)));
        const total = Number(m[1]) * 60 + Number(m[2]) + mins;
        const hh = Math.floor(total / 60) % 24;
        const mm = String(total % 60).padStart(2, '0');
        return formatTime12h(`${String(hh).padStart(2, '0')}:${mm}`);
      },
      applyPreset(n, o, dur) {
        this.name = n;
        this.openTime = o;
        this.autoCloseMinutes = dur;
        this.formError = '';
      },
      async act(body) {
        this.busy = true;
        try {
          const res = await apiFetch(`/api/v1/groups/${this.code}/schedules/`, { method: 'POST', body: JSON.stringify(body) });
          this.rotationScope = res.rotation_scope;
          this.schedules = res.schedules;
          this.formError = '';
          pushToast('Poll times updated', 'success');
        } catch (e) {
          this.formError = e instanceof ApiError ? e.message : "Couldn't save poll times";
          pushToast(this.formError, 'error');
        } finally {
          this.busy = false;
        }
      },
      async createSchedule() {
        const dur = Number(this.autoCloseMinutes);
        if (!Number.isFinite(dur) || dur < 15 || dur > 240) {
          this.formError = 'Close automatically after must be between 15 and 240 minutes.';
          return;
        }
        await this.act({
          action: 'create',
          name: this.name || 'Tea time',
          open_time: this.openTime,
          auto_close_minutes: dur,
          default_shop_id: this.shopId || null,
        });
        this.name = '';
      },
      async deleteSchedule(s) {
        const ok = await openConfirm({
          title: `Delete "${s.name}"?`,
          description: "Future polls won't open automatically for this time. Past polls and bills stay saved.",
          confirmLabel: 'Delete poll time',
          destructive: true,
        });
        if (ok) await this.act({ action: 'delete', schedule_id: s.id });
      },
    };
  });
});
