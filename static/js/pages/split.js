import { apiFetch, ApiError } from '../api.js';
import { connectGroupWs } from '../ws.js';
import { readPageState, pushToast, openConfirm, formatTime12h } from '../ui.js';

document.addEventListener('alpine:init', () => {
  window.Alpine.data('splitPage', () => {
    const init = readPageState();
    return {
      data: init,
      showAddCustom: false,
      customForm: { name: '', quantity: 1, price: '' },
      customBusy: false,
      editingCustomId: null,
      editingPrice: '',
      _closeWs: null,
      init() {
        const code = this.bill.group_code;
        if (code) {
          this._closeWs = connectGroupWs(code, {
            onReconnect: () => this.refresh(),
            onMessage: (msg) => {
              if (msg.bill_id === this.bill.id || msg.type === 'split_event') this.refresh();
            },
          });
        }
      },
      destroy() {
        this._closeWs?.();
      },
      fmt12: (v) => formatTime12h(v),
      get bill() { return this.data.bill || {}; },
      get lines() { return this.data.lines || []; },
      get events() { return this.data.events || []; },
      get myLine() { return this.data.my_line || null; },
      get isPayer() { return Boolean(this.data.is_payer); },
      get isOwner() { return Boolean(this.data.is_owner); },
      get upiUrl() { return this.data.upi_url || ''; },
      get upiQr() { return this.data.upi_qr_svg || ''; },
      get requestedLines() { return this.lines.filter((l) => l.status === 'requested'); },
      get progressPct() {
        const total = this.bill.total_count || 1;
        return Math.round(((this.bill.settled_count || 0) / total) * 100);
      },
      async refresh() {
        try {
          this.data = await apiFetch(`/api/v1/bills/${this.bill.id}/split/`);
        } catch {
          // silent
        }
      },
      async lineAction(lineId, action, body = {}) {
        try {
          this.data = await apiFetch(`/api/v1/bill-lines/${lineId}/${action}/`, {
            method: 'POST',
            idempotencyKey: `split-${lineId}-${action}-${Date.now()}`,
            body: JSON.stringify(body),
          });
          pushToast('Updated!', 'success');
        } catch (e) {
          pushToast(e instanceof ApiError ? e.message : "Couldn't update split", 'error');
        }
      },
      async markAllPaid() {
        const ok = await openConfirm({
          title: 'Mark everyone paid?',
          description: 'This marks all pending shares on this split as paid.',
          confirmLabel: 'Mark all paid',
        });
        if (!ok) return;
        try {
          this.data = await apiFetch(`/api/v1/bills/${this.bill.id}/mark-all-paid/`, {
            method: 'POST',
            idempotencyKey: `markall-${this.bill.id}-${Date.now()}`,
          });
          pushToast('All settled!', 'success');
        } catch (e) {
          pushToast(e instanceof ApiError ? e.message : 'Failed', 'error');
        }
      },
      async remind() {
        try {
          const res = await apiFetch(`/api/v1/bills/${this.bill.id}/remind/`, { method: 'POST' });
          pushToast(`Sent ${res.reminded} reminder(s)`, 'success');
        } catch (e) {
          pushToast(e instanceof ApiError ? e.message : 'Could not send reminders', 'error');
        }
      },
      async addCustomItem() {
        const name = (this.customForm.name || '').trim();
        if (!name) return;
        this.customBusy = true;
        try {
          this.data = await apiFetch(`/api/v1/bills/${this.bill.id}/custom-items/`, {
            method: 'POST',
            body: JSON.stringify({
              name,
              quantity: Number(this.customForm.quantity) || 1,
              price: this.customForm.price === '' ? null : this.customForm.price,
            }),
          });
          this.customForm = { name: '', quantity: 1, price: '' };
          this.showAddCustom = false;
          pushToast('Extra item added!', 'success');
        } catch (e) {
          pushToast(e instanceof ApiError ? e.message : 'Could not add item', 'error');
        } finally {
          this.customBusy = false;
        }
      },
      startEditPrice(ci) {
        this.editingCustomId = ci.id;
        this.editingPrice = ci.unit_price || '';
      },
      async saveCustomPrice(ci) {
        try {
          this.data = await apiFetch(`/api/v1/bills/${this.bill.id}/custom-items/${ci.id}/`, {
            method: 'PATCH',
            body: JSON.stringify({
              price: this.editingPrice === '' ? null : this.editingPrice,
            }),
          });
          this.editingCustomId = null;
          this.editingPrice = '';
          pushToast('Price updated!', 'success');
        } catch (e) {
          pushToast(e instanceof ApiError ? e.message : 'Could not update price', 'error');
        }
      },
      async removeCustomItem(ci) {
        const ok = await openConfirm({
          title: `Remove ${ci.name}?`,
          description: 'This updates the split amount right away.',
          confirmLabel: 'Remove',
          destructive: true,
        });
        if (!ok) return;
        try {
          this.data = await apiFetch(`/api/v1/bills/${this.bill.id}/custom-items/${ci.id}/`, {
            method: 'DELETE',
          });
          pushToast('Item removed', 'success');
        } catch (e) {
          pushToast(e instanceof ApiError ? e.message : 'Could not remove item', 'error');
        }
      },
    };
  });
});
