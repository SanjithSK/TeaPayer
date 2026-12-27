import { apiFetch, ApiError, getCsrfToken } from '../api.js';
import { readPageState, pushToast, formatTime12h } from '../ui.js';

document.addEventListener('alpine:init', () => {
  window.Alpine.data('homePage', () => {
    const init = readPageState();
    return {
      announcements: init.announcements || [],
      groups: init.groups || [],
      showActions: Boolean(init.prefill_join),
      groupName: 'Office Tea',
      inviteCode: init.prefill_join || '',
      busy: false,
      editingGroup: null,
      formatAmt(val) {
        const n = Number(val || 0);
        return Number.isInteger(n) ? String(n) : n.toFixed(2);
      },
      groupTimeLabel(g) {
        const p = g.latest_poll;
        if (!p) return '';
        const todayIso = new Date().toISOString().slice(0, 10);
        if (p.date === todayIso) {
          return formatTime12h(p.opens_at);
        }
        try {
          const d = new Date(p.date + 'T00:00:00');
          return d.toLocaleDateString('en-IN', { day: 'numeric', month: 'short' });
        } catch {
          return p.date;
        }
      },
      groupPreview(g) {
        const p = g.latest_poll;
        if (!p) return `${g.member_count || 1} member${(g.member_count || 1) === 1 ? '' : 's'} · No polls yet`;
        const statusPrefix = p.status === 'open' ? 'Open · ' : '';
        const payerPart = p.payer_name ? ` · ${p.payer_name} pays` : '';
        return `${statusPrefix}${p.title}${payerPart}`;
      },
      triggerIconPicker(group) {
        this.editingGroup = group;
        this.$refs.iconInput.value = '';
        this.$refs.iconInput.click();
      },
      async onIconSelected(ev) {
        const file = ev.target.files?.[0];
        if (!file || !this.editingGroup) return;
        const g = this.editingGroup;
        const fd = new FormData();
        fd.append('image', file);
        try {
          const res = await fetch(`/api/v1/groups/${g.code}/image/`, {
            method: 'POST',
            headers: { 'X-CSRFToken': getCsrfToken() },
            body: fd,
          });
          const data = await res.json();
          if (!res.ok) {
            throw new Error(data.detail || 'Could not update group icon');
          }
          g.image_url = data.image_url;
          g.image_url_256 = data.image_url_256;
          pushToast('Group icon updated', 'success');
        } catch (e) {
          pushToast(e.message || 'Could not update group icon', 'error');
        } finally {
          this.editingGroup = null;
        }
      },
      async createGroup() {
        this.busy = true;
        try {
          const g = await apiFetch('/api/v1/groups/', {
            method: 'POST',
            idempotencyKey: `create-grp-${Date.now()}`,
            body: JSON.stringify({ name: this.groupName }),
          });
          window.location.href = `/groups/${g.code}/`;
        } catch (e) {
          pushToast(e instanceof ApiError ? e.message : "Couldn't create group", 'error');
        } finally {
          this.busy = false;
        }
      },
      async joinGroup() {
        this.busy = true;
        try {
          const g = await apiFetch('/api/v1/groups/join/', {
            method: 'POST',
            body: JSON.stringify({ invite_code: this.inviteCode }),
          });
          window.location.href = `/groups/${g.code}/`;
        } catch (e) {
          pushToast(e instanceof ApiError ? e.message : 'That invite code did not match any group', 'error');
        } finally {
          this.busy = false;
        }
      },
    };
  });
});
