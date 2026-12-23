import { apiFetch, ApiError } from '../api.js';
import { openConfirm, pushToast } from '../ui.js';

document.addEventListener('alpine:init', () => {
  window.Alpine.data('morePage', (code) => ({
    async leaveGroup() {
      const ok = await openConfirm({
        title: 'Leave this group?',
        description: 'You will stop receiving polls for this group until someone invites you back.',
        confirmLabel: 'Leave group',
        destructive: true,
      });
      if (!ok) return;
      try {
        const res = await apiFetch(`/api/v1/groups/${code}/settings/`, {
          method: 'POST',
          body: JSON.stringify({ action: 'leave' }),
        });
        if (res?.left) window.location.href = '/';
      } catch (e) {
        pushToast(e instanceof ApiError ? e.message : 'Could not leave group', 'error');
      }
    },
  }));
});
