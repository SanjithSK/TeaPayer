import { apiFetch, ApiError } from '../api.js';
import { readPageState, pushToast, openConfirm, copyText } from '../ui.js';

document.addEventListener('alpine:init', () => {
  window.Alpine.data('settingsPage', () => {
    const init = readPageState();
    return {
      code: init.code,
      isOwner: Boolean(init.is_owner),
      groupImage: init.image_url_256 || init.image_url || '',
      inviteCode: init.invite_code || '',
      members: init.members || [],
      copied: false,
      async copyInvite() {
        await copyText(this.inviteCode);
        this.copied = true;
        setTimeout(() => (this.copied = false), 2000);
      },
      async uploadGroupImage(e) {
        const file = e.target.files?.[0];
        if (!file) return;
        const fd = new FormData();
        fd.append('image', file);
        try {
          const res = await apiFetch(`/api/v1/groups/${this.code}/image/`, { method: 'POST', body: fd });
          this.groupImage = res.image_url_256 || res.image_url;
          pushToast('Group photo updated', 'success');
        } catch (err) {
          pushToast(err instanceof ApiError ? err.message : 'Upload failed', 'error');
        }
        e.target.value = '';
      },
      async removeGroupImage() {
        try {
          await apiFetch(`/api/v1/groups/${this.code}/image/`, { method: 'DELETE' });
          this.groupImage = '';
          pushToast('Group photo removed', 'success');
        } catch (err) {
          pushToast(err instanceof ApiError ? err.message : 'Failed', 'error');
        }
      },
      async act(body) {
        try {
          const res = await apiFetch(`/api/v1/groups/${this.code}/settings/`, { method: 'POST', body: JSON.stringify(body) });
          if (res?.left || res?.deleted) {
            window.location.href = '/';
            return;
          }
          if (res?.transferred) {
            window.location.href = `/groups/${this.code}/`;
            return;
          }
          this.inviteCode = res.invite_code || '';
          this.members = res.members;
          pushToast('Settings updated', 'success');
        } catch (e) {
          pushToast(e instanceof ApiError ? e.message : "Couldn't update settings", 'error');
        }
      },
      async transferOwnership(m) {
        const ok = await openConfirm({
          title: `Transfer ownership to ${m.name}?`,
          description: 'You will become a regular member and lose owner editing rights immediately.',
          confirmLabel: 'Transfer ownership',
          destructive: true,
        });
        if (ok) await this.act({ action: 'transfer_ownership', member_id: m.id });
      },
      async deleteGroup() {
        const ok = await openConfirm({
          title: 'Delete this group?',
          description: 'This disables the group for all members.',
          confirmLabel: 'Delete group',
          destructive: true,
        });
        if (ok) await this.act({ action: 'delete_group' });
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
