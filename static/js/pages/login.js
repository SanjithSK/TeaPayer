import { apiFetch, ApiError } from '../api.js';
import { readPageState, pushToast } from '../ui.js';

document.addEventListener('alpine:init', () => {
  window.Alpine.data('loginPage', () => {
    const init = readPageState();
    return {
      email: '',
      code: '',
      step: 'email',
      busy: false,
      error: '',
      nextUrl: init.next || '/',
      googleClientId: init.google_client_id || '',
      init() {
        if (this.googleClientId && window.google?.accounts?.id) {
          window.google.accounts.id.initialize({
            client_id: this.googleClientId,
            callback: (resp) => this.handleGoogle(resp.credential),
          });
          const el = document.getElementById('google-btn-slot');
          if (el) window.google.accounts.id.renderButton(el, { theme: 'outline', size: 'large', width: 280 });
        }
      },
      async handleGoogle(credential) {
        this.busy = true;
        this.error = '';
        try {
          await apiFetch('/api/v1/auth/google/', { method: 'POST', body: JSON.stringify({ credential }) });
          window.location.href = this.nextUrl;
        } catch (e) {
          this.error = e instanceof ApiError ? e.message : 'Google sign-in failed.';
        } finally {
          this.busy = false;
        }
      },
      async requestCode() {
        this.busy = true;
        this.error = '';
        try {
          await apiFetch('/api/v1/auth/email-code/request/', {
            method: 'POST',
            body: JSON.stringify({ email: this.email }),
          });
          this.step = 'code';
          pushToast('6-digit code sent! Check your email (or terminal in dev).', 'success');
        } catch (e) {
          this.error = e instanceof ApiError ? e.message : 'Could not send code.';
        } finally {
          this.busy = false;
        }
      },
      async verifyCode() {
        this.busy = true;
        this.error = '';
        try {
          await apiFetch('/api/v1/auth/email-code/verify/', {
            method: 'POST',
            body: JSON.stringify({ email: this.email, code: this.code }),
          });
          window.location.href = this.nextUrl;
        } catch (e) {
          this.error = e instanceof ApiError ? e.message : 'Invalid or expired code.';
        } finally {
          this.busy = false;
        }
      },
    };
  });
});
