import { apiFetch, ApiError } from '../api.js';
import { readPageState, pushToast, openConfirm } from '../ui.js';

document.addEventListener('alpine:init', () => {
  window.Alpine.data('groupInfoPage', () => {
    const init = readPageState();
    return {
      info: init,
      search: '',
      selectedMember: null,
      get filteredMembers() {
        const q = this.search.trim().toLowerCase();
        const list = this.info.members || [];
        if (!q) return list;
        return list.filter((m) => (m.name || '').toLowerCase().includes(q));
      },
      fmtDate(iso) {
        if (!iso) return '';
        const d = new Date(iso);
        if (Number.isNaN(d.getTime())) return '';
        return d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' });
      },
      async reload() {
        this.info = await apiFetch(`/api/v1/groups/${this.info.code}/info/`);
      },
      async makeAdmin(m) {
        const ok = await openConfirm({
          title: `Make ${m.name} the group admin?`,
          description: `You will become a regular member and lose group admin rights immediately.`,
          confirmLabel: 'Make group admin',
          destructive: true,
        });
        if (!ok) return;
        try {
          await apiFetch(`/api/v1/groups/${this.info.code}/settings/`, {
            method: 'POST',
            body: JSON.stringify({ action: 'transfer_ownership', member_id: m.id }),
          });
          this.selectedMember = null;
          await this.reload();
          pushToast(`${m.name} is now the group admin`, 'success');
        } catch (e) {
          pushToast(e instanceof ApiError ? e.message : 'Could not transfer admin role', 'error');
        }
      },
      async removeMember(m) {
        const ok = await openConfirm({
          title: `Remove ${m.name} from group?`,
          description: `${m.name} will no longer see this group. Their past order and bill history stays saved.`,
          confirmLabel: 'Remove from group',
          destructive: true,
        });
        if (!ok) return;
        try {
          await apiFetch(`/api/v1/groups/${this.info.code}/settings/`, {
            method: 'POST',
            body: JSON.stringify({ action: 'remove_member', member_id: m.id }),
          });
          this.selectedMember = null;
          await this.reload();
          pushToast('Member removed', 'success');
        } catch (e) {
          pushToast(e instanceof ApiError ? e.message : 'Could not remove member', 'error');
        }
      },
    };
  });
});
