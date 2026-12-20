import { apiFetch, ApiError } from '../api.js';
import { readPageState, pushToast, openConfirm, copyText } from '../ui.js';

document.addEventListener('alpine:init', () => {
  window.Alpine.data('settingsPage', () => {
    const init = readPageState();
    return {
      code: init.code,
      inviteCode: init.invite_code,
      members: init.members || [],
      copied: false,
      async copyInvite() {
        await copyText(this.inviteCode);
        this.copied = true;
        setTimeout(() => (this.copied = false), 2000);
      },
      async act(body) {
        try {
          const res = await apiFetch(`/api/v1/groups/${this.code}/settings/`, { method: 'POST', body: JSON.stringify(body) });
          if (res?.left) {
            window.location.href = '/';
            return;
          }
          this.inviteCode = res.invite_code;
          this.members = res.members;
          pushToast('Settings updated', 'success');
        } catch (e) {
          pushToast(e instanceof ApiError ? e.message : "Couldn't update settings", 'error');
        }
      },
      async removeMember(m) {
        const ok = await openConfirm({
          title: `Remove ${m.name}?`,
          description: `${m.name} will no longer see this group. Their past order and bill history stays saved.`,
          confirmLabel: 'Remove member',
          destructive: true,
        });
        if (ok) await this.act({ action: 'remove_member', member_id: m.id });
      },
      async leaveGroup() {
        const ok = await openConfirm({
          title: 'Leave this group?',
          description: 'You will stop receiving polls for this group until someone invites you back.',
          confirmLabel: 'Leave group',
          destructive: true,
        });
        if (ok) await this.act({ action: 'leave' });
      },
    };
  });
});
