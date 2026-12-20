import { apiFetch } from './api.js';
import { registerGlobalUI, pushToast } from './ui.js';

window.chaiLogout = async () => {
  try {
    await apiFetch('/api/v1/auth/logout/', { method: 'POST' });
    window.location.href = '/login/';
  } catch {
    pushToast('Could not log out', 'error');
  }
};

document.addEventListener('alpine:init', () => {
  registerGlobalUI(window.Alpine);
});
