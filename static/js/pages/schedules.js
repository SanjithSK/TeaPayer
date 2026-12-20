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
      closeTime: '15:45',
      shopId: '',
      formError: '',
      busy: false,
      fmt12: (t) => formatTime12h(t),
      applyPreset(n, o, c) {
        this.name = n;
        this.openTime = o;
        this.closeTime = c;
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
        if (this.closeTime <= this.openTime) {
          this.formError = 'Close time must be after open time.';
          return;
        }
        await this.act({
          action: 'create',
          name: this.name || 'Tea time',
          open_time: this.openTime,
          close_time: this.closeTime,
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
