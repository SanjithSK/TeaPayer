import { apiFetch, ApiError, getCsrfToken } from '../api.js';
import { connectGroupWs } from '../ws.js';
import { animateSpinner } from '../spinner.js';
import { readPageState, pushToast, openConfirm, copyText, formatTime12h, formatRelativeDeadline } from '../ui.js';

document.addEventListener('alpine:init', () => {
  window.Alpine.data('groupChatPage', () => {
    const init = readPageState();
    const code = init.group?.code || '';
    const tl = init.timeline || { polls: [], has_more: false, next_before_id: null, pending_dues: { total_i_owe: '0.00', unpaid_poll_count: 0, unpaid_polls: [] } };
    const initialPolls = tl.polls || [];
    const defaultExpanded = {};
    if (initialPolls.length > 0) {
      defaultExpanded[initialPolls[initialPolls.length - 1].id] = true;
    }

    return {
      code,
      state: init,
      polls: initialPolls,
      hasMore: Boolean(tl.has_more),
      nextBeforeId: tl.next_before_id || null,
      pendingDues: tl.pending_dues || { total_i_owe: '0.00', unpaid_poll_count: 0, unpaid_polls: [] },
      loadingMore: false,
      wsConnected: true,
      expandedOrders: {},
      expandedPolls: defaultExpanded,
      openMenuPollId: null,
      deleteTarget: null,
      deleteBusy: false,
      deleteForm: { reason: '', notify: false, confirmText: '', requiresTyped: false },
      addItemTarget: null,
      addItemBusy: false,
      addItemForm: { name: '', price: '', category: 'snacks' },
      copiedSummaryId: null,
      duesOpen: false,
      spinner: null,
      spinnerWinner: null,
      startOpen: false,
      startBusy: false,
      startForm: { name: 'Tea now', duration: '60', notify: true, countsTowardRotation: true },
      _closeWs: null,
      _lastScrollPollAt: 0,

      get isAdmin() {
        return Boolean(this.state.is_admin || this.state.is_owner);
      },
      get memberCountText() {
        const n = (this.state.active_members || []).length || 1;
        return `${n} member${n === 1 ? '' : 's'} · Tap for info`;
      },

      init() {
        this.$nextTick(() => this.scrollToBottom());
        this._closeWs = connectGroupWs(this.code, {
          onStatus: (ok) => { this.wsConnected = ok; },
          onReconnect: () => this.refreshLatest(),
          onMessage: (msg) => {
            if (msg.type === 'payer_picked') {
              const sp = msg.spinner || msg.pick?.spinner;
              if (sp && sp.candidates?.length) {
                this.runLiveSpinner(sp);
              } else {
                this.refreshLatest(true);
              }
            } else if (msg.event === 'poll.deleted' && msg.poll_id) {
              this.polls = this.polls.filter((x) => x.id !== msg.poll_id);
              this.refreshLatest(false);
            } else {
              this.refreshLatest(false);
            }
          },
        });
      },
      destroy() {
        this._closeWs?.();
      },

      fmt12: (v) => formatTime12h(v),
      fmtRel: (v) => formatRelativeDeadline(v),
      formatAmt(val) {
        const n = Number(val || 0);
        return Number.isInteger(n) ? String(n) : n.toFixed(2);
      },
      formatDateChip(isoDate) {
        const today = new Date().toISOString().slice(0, 10);
        const y = new Date(Date.now() - 86400000).toISOString().slice(0, 10);
        if (isoDate === today) return 'Today';
        if (isoDate === y) return 'Yesterday';
        try {
          return new Date(isoDate + 'T00:00:00').toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' });
        } catch {
          return isoDate;
        }
      },

      scrollToBottom() {
        const el = this.$refs.scrollBox;
        if (el) el.scrollTop = el.scrollHeight;
      },

      onScroll(ev) {
        const el = ev.target;
        if (el.scrollTop < 100 && this.hasMore && !this.loadingMore) {
          const now = Date.now();
          if (now - this._lastScrollPollAt > 500) {
            this._lastScrollPollAt = now;
            this.loadMorePolls();
          }
        }
      },

      async loadMorePolls() {
        if (!this.hasMore || !this.nextBeforeId || this.loadingMore) return;
        const el = this.$refs.scrollBox;
        const prevHeight = el ? el.scrollHeight : 0;
        const prevTop = el ? el.scrollTop : 0;
        this.loadingMore = true;
        try {
          const data = await apiFetch(`/api/v1/groups/${this.code}/timeline/?before_id=${this.nextBeforeId}&limit=10`);
          const older = data.polls || [];
          const existingIds = new Set(this.polls.map((p) => p.id));
          const uniqueOlder = older.filter((p) => !existingIds.has(p.id));
          this.polls = [...uniqueOlder, ...this.polls];
          this.hasMore = Boolean(data.has_more);
          this.nextBeforeId = data.next_before_id || null;
          if (data.pending_dues) this.pendingDues = data.pending_dues;
          this.$nextTick(() => {
            if (el) {
              el.scrollTop = prevTop + (el.scrollHeight - prevHeight);
            }
          });
        } catch {
          pushToast('Could not load earlier polls', 'error');
        } finally {
          this.loadingMore = false;
        }
      },

      async refreshLatest(scrollDown = false) {
        try {
          const data = await apiFetch(`/api/v1/groups/${this.code}/timeline/?limit=10`);
          const latestMap = new Map((data.polls || []).map((p) => [p.id, p]));
          // Merge latest polls into currently loaded history without losing older scrolled pages
          const updated = this.polls.map((p) => latestMap.get(p.id) || p);
          const existingIds = new Set(this.polls.map((p) => p.id));
          const brandNew = (data.polls || []).filter((p) => !existingIds.has(p.id));
          this.polls = [...updated, ...brandNew].sort((a, b) => a.id - b.id);
          if (brandNew.length > 0) {
            const nextExp = { ...this.expandedPolls };
            brandNew.forEach((bp) => { nextExp[bp.id] = true; });
            this.expandedPolls = nextExp;
          }
          if (data.pending_dues) this.pendingDues = data.pending_dues;
          if (scrollDown && brandNew.length > 0) {
            this.$nextTick(() => this.scrollToBottom());
          }
        } catch {
          // ignore background refresh errors
        }
      },

      runLiveSpinner(sp) {
        this.spinnerWinner = null;
        this.spinner = sp;
        this.$nextTick(() => {
          animateSpinner('live-spinner-canvas', sp, {
            onDone: () => {
              this.spinnerWinner = { name: sp.winner_name || sp.candidates[sp.winner_index]?.name || '' };
              setTimeout(() => {
                this.spinner = null;
                this.spinnerWinner = null;
                this.refreshLatest(true);
              }, 1600);
            },
          });
        });
      },

      triggerGroupIconPicker() {
        this.$refs.groupIconInput.value = '';
        this.$refs.groupIconInput.click();
      },
      async onGroupIconSelected(ev) {
        const file = ev.target.files?.[0];
        if (!file) return;
        const fd = new FormData();
        fd.append('image', file);
        try {
          const res = await fetch(`/api/v1/groups/${this.code}/image/`, {
            method: 'POST',
            headers: { 'X-CSRFToken': getCsrfToken() },
            body: fd,
          });
          const data = await res.json();
          if (!res.ok) throw new Error(data.detail || 'Could not update group icon');
          this.state.group.image_url = data.image_url;
          this.state.group.image_url_256 = data.image_url_256;
          pushToast('Group icon updated', 'success');
        } catch (e) {
          pushToast(e.message || 'Could not update group icon', 'error');
        }
      },

      async openDuesModal() {
        this.duesOpen = true;
        try {
          this.pendingDues = await apiFetch(`/api/v1/groups/${this.code}/my-dues/`);
        } catch {
          // keep current dues
        }
      },

      async requestPaid(u) {
        try {
          await apiFetch(`/api/v1/bill-lines/${u.line_id}/request-paid/`, {
            method: 'POST',
            body: JSON.stringify({ method: 'upi' }),
          });
          pushToast('Marked as paid! Waiting for payer to confirm.', 'success');
          await this.openDuesModal();
          this.refreshLatest(false);
        } catch (e) {
          pushToast(e instanceof ApiError ? e.message : 'Could not update payment', 'error');
        }
      },

      getQty(poll, itemId) {
        const items = poll.my_vote?.items || [];
        const found = items.find((x) => String(x.item_id) === String(itemId));
        return found ? found.quantity : 0;
      },

      getNoSugarQty(poll, itemId) {
        const items = poll.my_vote?.items || [];
        const found = items.find((x) => String(x.item_id) === String(itemId));
        return found ? (found.without_sugar_qty || 0) : 0;
      },

      setNoSugarQty(poll, item, nextNs) {
        const current = [...(poll.my_vote?.items || [])];
        const idx = current.findIndex((x) => String(x.item_id) === String(item.id));
        if (idx < 0) return;
        const clamped = Math.max(0, Math.min(current[idx].quantity, nextNs));
        current[idx] = { ...current[idx], without_sugar_qty: clamped };
        this.savePollItems(poll, current);
      },

      changeNoSugarQty(poll, item, delta) {
        const cur = this.getNoSugarQty(poll, item.id);
        this.setNoSugarQty(poll, item, cur + delta);
      },

      async savePollItems(poll, nextItems) {
        try {
          await apiFetch(`/api/v1/groups/${this.code}/polls/${poll.id}/vote/`, {
            method: 'POST',
            body: JSON.stringify({ items: nextItems }),
          });
          pushToast('Vote saved', 'success');
          await this.refreshLatest(false);
        } catch (e) {
          pushToast(e instanceof ApiError ? e.message : 'Could not save vote', 'error');
        }
      },

      toggleItem(poll, item) {
        const current = [...(poll.my_vote?.items || [])];
        const idx = current.findIndex((x) => String(x.item_id) === String(item.id));
        if (idx >= 0) {
          current.splice(idx, 1);
        } else {
          current.push({ item_id: String(item.id), quantity: 1, without_sugar_qty: 0 });
        }
        this.savePollItems(poll, current);
      },

      changeQty(poll, item, delta) {
        const current = [...(poll.my_vote?.items || [])];
        const idx = current.findIndex((x) => String(x.item_id) === String(item.id));
        if (idx < 0) return;
        const nextQty = current[idx].quantity + delta;
        if (nextQty <= 0) {
          current.splice(idx, 1);
        } else {
          const clampedQty = Math.min(5, nextQty);
          const clampedNs = Math.min(clampedQty, current[idx].without_sugar_qty || 0);
          current[idx] = { ...current[idx], quantity: clampedQty, without_sugar_qty: clampedNs };
        }
        this.savePollItems(poll, current);
      },

      async markNotToday(poll) {
        if (poll.payer?.is_me) {
          pushToast('As payer, you cannot mark Not today.', 'error');
          return;
        }
        try {
          await apiFetch(`/api/v1/groups/${this.code}/polls/${poll.id}/vote/`, {
            method: 'POST',
            body: JSON.stringify({ choice: 'skip' }),
          });
          pushToast('Marked Not today', 'success');
          await this.refreshLatest(false);
        } catch (e) {
          pushToast(e instanceof ApiError ? e.message : 'Could not save vote', 'error');
        }
      },

      async markPayerPaidOfflineAndRespin(poll) {
        const payerName = poll.payer?.name || 'this payer';
        const ok = await openConfirm({
          title: 'Mark paid offline & re-spin?',
          description: `${payerName} will be marked as paid offline for this round and removed from the wheel. A new live spin will pick another payer.`,
          confirmLabel: 'Mark paid & re-spin',
        });
        if (!ok) return;
        try {
          await apiFetch(`/api/v1/groups/${this.code}/polls/${poll.id}/repick/`, {
            method: 'POST',
            body: JSON.stringify({ mode: 'paid_offline', reason: 'Marked paid offline by admin' }),
          });
          pushToast('Spinning for a new payer...', 'info');
        } catch (e) {
          pushToast(e instanceof ApiError ? e.message : 'Could not re-spin payer', 'error');
        }
      },

      async extendPoll(poll) {
        try {
          await apiFetch(`/api/v1/groups/${this.code}/polls/${poll.id}/extend/`, { method: 'POST' });
          pushToast('Added 15 minutes', 'success');
          this.refreshLatest(false);
        } catch (e) {
          pushToast(e instanceof ApiError ? e.message : 'Could not extend poll', 'error');
        }
      },

      async closePoll(poll) {
        const ok = await openConfirm({
          title: 'Close poll & generate bill?',
          description: 'Members will no longer be able to change votes, and the bill split will be created for the selected payer.',
          confirmLabel: 'Close & bill',
        });
        if (!ok) return;
        try {
          await apiFetch(`/api/v1/groups/${this.code}/polls/${poll.id}/close/`, { method: 'POST' });
          pushToast('Poll closed & bill created', 'success');
          this.refreshLatest(false);
        } catch (e) {
          pushToast(e instanceof ApiError ? e.message : 'Could not close poll', 'error');
        }
      },

      toggleOrders(pollId) {
        this.expandedOrders = { ...this.expandedOrders, [pollId]: !this.expandedOrders[pollId] };
      },

      isPollExpanded(poll) {
        return Boolean(this.expandedPolls[poll.id]);
      },

      togglePollExpand(poll) {
        this.expandedPolls = { ...this.expandedPolls, [poll.id]: !this.expandedPolls[poll.id] };
      },

      async copySummary(poll) {
        const text = poll.order_summary?.copy_text || '';
        if (!text) return;
        try {
          await copyText(text);
          this.copiedSummaryId = poll.id;
          pushToast('Order summary copied!', 'success');
          setTimeout(() => {
            if (this.copiedSummaryId === poll.id) this.copiedSummaryId = null;
          }, 2000);
        } catch {
          pushToast('Could not copy summary', 'error');
        }
      },

      openAddItemModal(poll) {
        this.addItemTarget = poll;
        this.addItemForm = { name: '', price: '', category: 'snacks' };
      },

      async submitAddPollItem() {
        const poll = this.addItemTarget;
        if (!poll) return;
        this.addItemBusy = true;
        try {
          await apiFetch(`/api/v1/groups/${this.code}/polls/${poll.id}/items/`, {
            method: 'POST',
            body: JSON.stringify({
              name: this.addItemForm.name,
              price: this.addItemForm.price,
              category: this.addItemForm.category,
            }),
          });
          this.addItemTarget = null;
          pushToast('Item added to this poll!', 'success');
          await this.refreshLatest(false);
        } catch (e) {
          pushToast(e instanceof ApiError ? e.message : 'Could not add item', 'error');
        } finally {
          this.addItemBusy = false;
        }
      },

      openDeleteModal(poll) {
        this.deleteTarget = poll;
        this.deleteForm = {
          reason: '',
          notify: Boolean(poll.bill),
          confirmText: '',
          requiresTyped: false,
        };
      },

      async confirmDeletePoll() {
        const poll = this.deleteTarget;
        if (!poll) return;
        this.deleteBusy = true;
        try {
          await apiFetch(`/api/v1/polls/${poll.id}/`, {
            method: 'DELETE',
            idempotencyKey: `del-poll-${poll.id}-${Date.now()}`,
            body: JSON.stringify({
              reason: this.deleteForm.reason,
              notify: this.deleteForm.notify,
              confirm_text: this.deleteForm.confirmText,
            }),
          });
          this.polls = this.polls.filter((x) => x.id !== poll.id);
          this.deleteTarget = null;
          pushToast('Poll deleted', 'success');
          this.refreshLatest(false);
        } catch (e) {
          if (e instanceof ApiError && e.code === 'confirm_required') {
            this.deleteForm.requiresTyped = true;
            pushToast('Type DELETE to confirm removing this poll with payments.', 'error');
          } else {
            pushToast(e instanceof ApiError ? e.message : 'Could not delete poll', 'error');
          }
        } finally {
          this.deleteBusy = false;
        }
      },

      openStartModal() {
        this.startForm = { name: 'Tea now', duration: '60', notify: true, countsTowardRotation: true };
        this.startOpen = true;
      },

      async submitStartPoll() {
        this.startBusy = true;
        try {
          await apiFetch(`/api/v1/groups/${this.code}/polls/start-now/`, {
            method: 'POST',
            idempotencyKey: `start-${this.code}-${Date.now()}`,
            body: JSON.stringify({
              name: this.startForm.name || 'Tea now',
              duration: this.startForm.duration,
              notify: this.startForm.notify,
              counts_toward_rotation: this.startForm.countsTowardRotation,
            }),
          });
          this.startOpen = false;
          pushToast('Poll started! Spinning for payer...', 'success');
          // WebSocket will also fire payer_picked, which runs the live spinner & refreshes
        } catch (e) {
          pushToast(e instanceof ApiError ? e.message : 'Could not start poll', 'error');
        } finally {
          this.startBusy = false;
        }
      },
    };
  });
});
