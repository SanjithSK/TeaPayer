import { apiFetch, ApiError } from '../api.js';
import { readPageState, pushToast, openConfirm } from '../ui.js';

document.addEventListener('alpine:init', () => {
  window.Alpine.data('turnsPage', () => {
    const init = readPageState();
    return {
      code: init.code || '',
      isOwner: Boolean(init.is_owner),
      cycleNumber: init.cycle_number || 1,
      entries: init.entries || [],
      allTime: init.all_time || [],
      rotationResetAt: init.rotation_reset_at || null,
      defaultOfflineDate: init.default_offline_date || '',
      showHelp: false,
      offlineTarget: null,
      offlineDate: init.default_offline_date || '',
      offlineNote: '',
      fmtDate(iso) {
        if (!iso) return '';
        const d = new Date(iso);
        if (Number.isNaN(d.getTime())) return iso;
        return d.toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' });
      },
      applyState(res) {
        this.cycleNumber = res.cycle_number || 1;
        this.entries = res.entries || [];
        this.allTime = res.all_time || [];
        this.rotationResetAt = res.rotation_reset_at || null;
        if (res.default_offline_date) this.defaultOfflineDate = res.default_offline_date;
      },
      openOfflineModal(entry) {
        this.offlineTarget = entry;
        this.offlineDate = this.defaultOfflineDate;
        this.offlineNote = '';
      },
      async confirmOffline() {
        if (!this.offlineTarget) return;
        try {
          const res = await apiFetch(`/api/v1/groups/${this.code}/fairness/`, {
            method: 'POST',
            body: JSON.stringify({
              action: 'mark_paid_offline',
              member_id: this.offlineTarget.member_id,
              offline_date: this.offlineDate || null,
              note: this.offlineNote,
            }),
          });
          this.applyState(res);
          pushToast(`${this.offlineTarget.name} marked paid offline`, 'success');
          this.offlineTarget = null;
        } catch (e) {
          pushToast(e instanceof ApiError ? e.message : 'Could not update', 'error');
        }
      },
      async undoOffline(entry) {
        const ok = await openConfirm({
          title: `Remove offline mark for ${entry.name}?`,
          description: 'They will return to waiting in the current round.',
          confirmLabel: 'Remove',
        });
        if (!ok) return;
        try {
          const res = await apiFetch(`/api/v1/groups/${this.code}/fairness/`, {
            method: 'POST',
            body: JSON.stringify({ action: 'unmark_paid_offline', member_id: entry.member_id }),
          });
          this.applyState(res);
          pushToast('Offline mark removed', 'success');
        } catch (e) {
          pushToast(e instanceof ApiError ? e.message : 'Could not update', 'error');
        }
      },
      async resetRoll() {
        const ok = await openConfirm({
          title: 'Reset turn order (roll)?',
          description: 'Clears everyone’s paid status, offline marks, extra turns, and priority flags back to Round #1. Past bills and payment history stay safe.',
          confirmLabel: 'Reset roll',
          destructive: true,
        });
        if (!ok) return;
        try {
          const res = await apiFetch(`/api/v1/groups/${this.code}/fairness/`, {
            method: 'POST',
            body: JSON.stringify({ action: 'reset_rotation', reason: 'Reset from Turns page' }),
          });
          this.applyState(res);
          pushToast('Turn order reset to Round #1', 'success');
        } catch (e) {
          pushToast(e instanceof ApiError ? e.message : 'Could not reset roll', 'error');
        }
      },
    };
  });
});
