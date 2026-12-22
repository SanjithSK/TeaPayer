import { apiFetch, ApiError } from '../api.js';
import { readPageState, pushToast } from '../ui.js';

document.addEventListener('alpine:init', () => {
  window.Alpine.data('duesPage', () => {
    const init = readPageState();
    return {
      code: init.code,
      data: init,
      async refresh() {
        this.data = await apiFetch(`/api/v1/groups/${this.code}/dues/`);
      },
      async requestPaid(lineId) {
        try {
          await apiFetch(`/api/v1/bill-lines/${lineId}/request-paid/`, { method: 'POST', idempotencyKey: `req-${lineId}-${Date.now()}`, body: JSON.stringify({ method: 'UPI' }) });
          await this.refresh();
          pushToast('Marked as paid — waiting for confirmation', 'success');
        } catch (e) {
          pushToast(e instanceof ApiError ? e.message : 'Failed', 'error');
        }
      },
      async markPaid(lineId) {
        try {
          await apiFetch(`/api/v1/bill-lines/${lineId}/mark-paid/`, { method: 'POST', idempotencyKey: `mp-${lineId}-${Date.now()}`, body: JSON.stringify({ method: 'Cash' }) });
          await this.refresh();
          pushToast('Marked paid!', 'success');
        } catch (e) {
          pushToast(e instanceof ApiError ? e.message : 'Failed', 'error');
        }
      },
      async remindBill(billId) {
        try {
          const res = await apiFetch(`/api/v1/bills/${billId}/remind/`, { method: 'POST' });
          pushToast(`Sent ${res.reminded} reminder(s)`, 'success');
        } catch (e) {
          pushToast(e instanceof ApiError ? e.message : 'Failed', 'error');
        }
      },
    };
  });
});
