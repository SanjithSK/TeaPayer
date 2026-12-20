import { apiFetch, ApiError } from '../api.js';
import { readPageState, pushToast, openConfirm } from '../ui.js';

document.addEventListener('alpine:init', () => {
  window.Alpine.data('profilePage', () => {
    const init = readPageState();
    return {
      display_name: init.display_name || '',
      upi_id: init.upi_id || '',
      email_poll_opened: init.email_poll_opened ?? true,
      email_poll_reminder: init.email_poll_reminder ?? true,
      email_payer_picked: init.email_payer_picked ?? true,
      email_bill_reminder: init.email_bill_reminder ?? true,
      busy: false,
      error: '',
      async save() {
        this.busy = true;
        this.error = '';
        try {
          await apiFetch('/api/v1/auth/profile/', {
            method: 'PATCH',
            body: JSON.stringify({
              display_name: this.display_name,
              upi_id: this.upi_id,
              email_poll_opened: this.email_poll_opened,
              email_poll_reminder: this.email_poll_reminder,
              email_payer_picked: this.email_payer_picked,
              email_bill_reminder: this.email_bill_reminder,
            }),
          });
          pushToast('Profile saved', 'success');
        } catch (e) {
          this.error = e instanceof ApiError ? e.message : "Couldn't save profile";
          pushToast(this.error, 'error');
        } finally {
          this.busy = false;
        }
      },
      async deleteAccount() {
        const ok = await openConfirm({
          title: 'Delete your account?',
          description: 'Your name will be anonymized in past bills and you will be signed out.',
          confirmLabel: 'Delete my account',
          destructive: true,
        });
        if (!ok) return;
        try {
          await apiFetch('/api/v1/auth/profile/', { method: 'DELETE' });
          window.location.href = '/login/';
        } catch (e) {
          pushToast(e instanceof ApiError ? e.message : 'Could not delete account', 'error');
        }
      },
    };
  });
});
