import { apiFetch, ApiError } from '../api.js';
import { connectGroupWs } from '../ws.js';
import { readPageState, pushToast, openConfirm, copyText, formatTime12h, formatRelativeDeadline } from '../ui.js';

function drawWheelCanvas(canvas, candidates, angleDeg) {
  if (!canvas || !candidates.length) return;
  const ctx = canvas.getContext('2d');
  const size = canvas.width;
  const cx = size / 2;
  const cy = size / 2;
  const r = cx - 10;
  const colors = ['#E2672B', '#F2B33D', '#1F6662', '#E9A38F', '#B83A27'];
  const n = candidates.length;
  const slice = (Math.PI * 2) / n;

  ctx.clearRect(0, 0, size, size);
  ctx.save();
  ctx.translate(cx, cy);
  ctx.rotate((angleDeg * Math.PI) / 180);

  for (let i = 0; i < n; i++) {
    const start = i * slice - Math.PI / 2;
    const end = start + slice;
    ctx.beginPath();
    ctx.moveTo(0, 0);
    ctx.arc(0, 0, r, start, end);
    ctx.closePath();
    ctx.fillStyle = colors[i % colors.length];
    ctx.fill();
    ctx.lineWidth = 3;
    ctx.strokeStyle = '#2B1A10';
    ctx.stroke();

    ctx.save();
    ctx.rotate(start + slice / 2);
    ctx.textAlign = 'right';
    ctx.fillStyle = i % 5 === 2 || i % 5 === 4 ? '#FFF8E7' : '#2B1A10';
    ctx.font = 'bold 14px "DM Sans", sans-serif';
    const label = candidates[i].name.length > 12 ? candidates[i].name.slice(0, 11) + '…' : candidates[i].name;
    ctx.fillText(label, r - 14, 5);
    ctx.restore();
  }
  ctx.restore();

  // Pointer triangle at top
  ctx.beginPath();
  ctx.moveTo(cx - 10, 4);
  ctx.lineTo(cx + 10, 4);
  ctx.lineTo(cx, 20);
  ctx.closePath();
  ctx.fillStyle = '#2B1A10';
  ctx.fill();
}

document.addEventListener('alpine:init', () => {
  window.Alpine.data('pollPage', () => {
    const init = readPageState();
    const code = init.group?.code || '';
    const map = {};
    const nsMap = {};
    if (init.my_order && !init.my_order.is_skip) {
      for (const it of init.my_order.items || []) {
        map[String(it.item_id)] = it.quantity;
        nsMap[String(it.item_id)] = it.without_sugar_qty || 0;
      }
    } else if (init.my_vote && init.my_vote.choice !== 'skip') {
      map[String(init.my_vote.choice)] = init.my_vote.quantity || 1;
      nsMap[String(init.my_vote.choice)] = 0;
    }

    return {
      code,
      state: init,
      selectedItems: map,
      selectedNoSugar: nsMap,
      isSkip: Boolean(init.my_order?.is_skip || init.my_vote?.choice === 'skip'),
      savedFlash: false,
      wsConnected: true,
      adminOpen: false,
      repickMode: 'paid_offline',
      repickMemberId: '',
      repickReason: '',
      repickOfflineDate: init.default_offline_date || '',
      copiedLink: false,
      copiedSummary: false,
      setupDismissed: localStorage.getItem(`chai_setup_done_${code}`) === '1',
      introDismissed: localStorage.getItem(`chai_intro_done_${code}`) === '1',
      spinner: null,
      startOpen: false,
      startForm: { name: 'Tea now', duration: '60', notify: true, countsTowardRotation: true, shopIds: [], itemIds: [] },
      deleteOpen: false,
      deleteForm: { reason: '', notify: false, confirmText: '' },
      deletedPolls: [],
      customForm: { name: '', quantity: 1, price: '' },
      customBusy: false,
      _closeWs: null,
      init() {
        this._closeWs = connectGroupWs(this.code, {
          onStatus: (ok) => (this.wsConnected = ok),
          onReconnect: () => this.refresh(),
          onMessage: (msg) => {
            if (msg.type === 'payer_picked' && msg.spinner) {
              this.runSpinner(msg.spinner);
            } else {
              this.refresh();
            }
          },
        });
      },
      destroy() {
        this._closeWs?.();
      },
      fmt12: (v) => formatTime12h(v),
      fmtRel: (v) => formatRelativeDeadline(v),
      get poll() { return this.state.poll_state?.poll || null; },
      get items() { return this.state.poll_state?.items || []; },
      get orderSummary() { return this.state.poll_state?.order_summary || []; },
      get members() { return this.state.poll_state?.members || []; },
      get votedCount() { return this.state.poll_state?.voted_count || 0; },
      get totalMembers() { return this.state.poll_state?.total_members || 0; },
      get orderSummary() { return this.state.poll_state?.order_summary || { total_people: 0, total_items: 0, items: [], copy_text: '' }; },
      get myCustomItems() { return this.state.my_custom_items || []; },
      get adminLabel() { return this.state.admin_names?.[0] || 'your group admin'; },
      get inviteCode() { return this.state.group?.invite_code || this.code; },
      get inviteUrl() { return `${window.location.origin}/?join=${this.inviteCode}`; },
      get setupDoneCount() {
        const s = this.state.setup_progress;
        if (!s) return 0;
        return [s.has_shop, s.has_items, s.has_schedule, s.has_friends].filter(Boolean).length;
      },
      get showSetupCard() {
        return Boolean(this.state.is_admin && this.state.setup_progress && !this.setupDismissed && this.setupDoneCount < 4);
      },
      async refresh() {
        try {
          const pollId = this.poll?.id ? `?poll=${this.poll.id}` : '';
          const fresh = await apiFetch(`/api/v1/groups/${this.code}/today/${pollId}`);
          this.state = fresh;
          this.syncLocalOrderFromState();
        } catch {
          // ignore silent background refresh error
        }
      },
      syncLocalOrderFromState() {
        const nextMap = {};
        const nextNs = {};
        if (this.state.my_order && !this.state.my_order.is_skip) {
          for (const it of this.state.my_order.items || []) {
            nextMap[String(it.item_id)] = it.quantity;
            nextNs[String(it.item_id)] = it.without_sugar_qty || 0;
          }
          this.isSkip = false;
        } else if (this.state.my_order?.is_skip) {
          this.isSkip = true;
        } else {
          this.isSkip = false;
        }
        this.selectedItems = nextMap;
        this.selectedNoSugar = nextNs;
      },
      buildItemsPayload(itemsMap, nsMap) {
        return Object.entries(itemsMap).map(([item_id, quantity]) => ({
          item_id,
          quantity,
          without_sugar_qty: Math.max(0, Math.min(quantity, (nsMap && nsMap[item_id]) || 0)),
        }));
      },
      runSpinner(sp) {
        this.spinner = sp;
        this.$nextTick(() => {
          const canvas = document.getElementById('spinner-wheel-canvas');
          if (!canvas) return;
          const n = sp.candidates.length || 1;
          const sliceDeg = 360 / n;
          const targetAngle = 360 * (sp.extra_rotations || 4) - (sp.winner_index * sliceDeg + sliceDeg / 2);
          const start = performance.now();
          const dur = sp.duration_ms || 3200;
          const tick = (now) => {
            const p = Math.min(1, (now - start) / dur);
            const eased = 1 - Math.pow(1 - p, 3);
            drawWheelCanvas(canvas, sp.candidates, targetAngle * eased);
            if (p < 1) {
              requestAnimationFrame(tick);
            } else {
              setTimeout(() => {
                this.spinner = null;
                this.refresh();
              }, 700);
            }
          };
          requestAnimationFrame(tick);
        });
      },
      async saveVote(payload, prevItems, prevNoSugar, prevSkip) {
        const nextSkip = payload.choice === 'skip';
        const nextMap = {};
        const nextNs = {};
        if (!nextSkip && payload.items) {
          for (const it of payload.items) {
            nextMap[String(it.item_id)] = it.quantity;
            nextNs[String(it.item_id)] = Math.max(0, Math.min(it.quantity, it.without_sugar_qty || 0));
          }
        }
        this.isSkip = nextSkip;
        this.selectedItems = nextMap;
        this.selectedNoSugar = nextNs;

        try {
          const res = await apiFetch(`/api/v1/groups/${this.code}/polls/${this.poll.id}/vote/`, {
            method: 'POST',
            idempotencyKey: `vote-${this.poll.id}-${Date.now()}`,
            body: JSON.stringify(nextSkip ? { choice: 'skip' } : { items: payload.items || [] }),
          });
          if (res?.poll_state) this.state.poll_state = res.poll_state;
          this.savedFlash = true;
          setTimeout(() => (this.savedFlash = false), 1800);

          if (prevItems !== undefined) {
            const prevList = this.buildItemsPayload(prevItems, prevNoSugar);
            pushToast('Vote saved', 'success', {
              actionLabel: 'Undo',
              onAction: () => this.saveVote(prevSkip ? { choice: 'skip' } : { items: prevList }),
            });
          } else {
            pushToast('Vote saved', 'success');
          }
        } catch (e) {
          this.selectedItems = prevItems || {};
          this.selectedNoSugar = prevNoSugar || {};
          this.isSkip = Boolean(prevSkip);
          pushToast(e instanceof ApiError ? e.message : "Couldn't save, check your connection and try again", 'error');
        }
      },
      buildItemsList(mapObj, sugarObj) {
        return Object.entries(mapObj).map(([item_id, quantity]) => ({
          item_id,
          quantity,
          sugar_option: sugarObj[item_id] === 'without' ? 'without' : 'with',
        }));
      },
      tapItem(itemId) {
        const key = String(itemId);
        const prevItems = { ...this.selectedItems };
        const prevNs = { ...this.selectedNoSugar };
        const prevSkip = this.isSkip;
        const nextMap = { ...this.selectedItems };
        const nextNs = { ...this.selectedNoSugar };
        if (nextMap[key]) {
          delete nextMap[key];
          delete nextNs[key];
        } else {
          nextMap[key] = 1;
          nextNs[key] = 0;
        }
        this.saveVote({ items: this.buildItemsPayload(nextMap, nextNs) }, prevItems, prevNs, prevSkip);
      },
      stepQty(itemId, delta) {
        const key = String(itemId);
        const prevItems = { ...this.selectedItems };
        const prevNs = { ...this.selectedNoSugar };
        const prevSkip = this.isSkip;
        const cur = prevItems[key] || 1;
        const next = cur + delta;
        const nextMap = { ...prevItems };
        const nextNs = { ...prevNs };
        if (next <= 0) {
          delete nextMap[key];
          delete nextNs[key];
        } else {
          const clamped = Math.min(5, next);
          nextMap[key] = clamped;
          nextNs[key] = Math.min(clamped, nextNs[key] || 0);
        }
        this.saveVote({ items: this.buildItemsPayload(nextMap, nextNs) }, prevItems, prevNs, prevSkip);
      },
      setSugar(itemId, withoutSugar) {
        const key = String(itemId);
        const qty = this.selectedItems[key] || 1;
        const prevItems = { ...this.selectedItems };
        const prevNs = { ...this.selectedNoSugar };
        const prevSkip = this.isSkip;
        const nextNs = { ...prevNs, [key]: withoutSugar ? qty : 0 };
        this.saveVote({ items: this.buildItemsPayload(prevItems, nextNs) }, prevItems, prevNs, prevSkip);
      },
      stepNoSugar(itemId, delta) {
        const key = String(itemId);
        const qty = this.selectedItems[key] || 1;
        const prevItems = { ...this.selectedItems };
        const prevNs = { ...this.selectedNoSugar };
        const prevSkip = this.isSkip;
        const nextVal = Math.max(0, Math.min(qty, (prevNs[key] || 0) + delta));
        const nextNs = { ...prevNs, [key]: nextVal };
        this.saveVote({ items: this.buildItemsPayload(prevItems, nextNs) }, prevItems, prevNs, prevSkip);
      },
      useYesterday() {
        const lo = this.state.last_order;
        if (!lo) return;
        const items = lo.items?.length
          ? lo.items
          : [{ item_id: lo.item_id, quantity: lo.quantity, without_sugar_qty: 0 }];
        this.saveVote({ items }, { ...this.selectedItems }, { ...this.selectedNoSugar }, this.isSkip);
      },
      skipToday() {
        this.saveVote({ choice: 'skip' }, { ...this.selectedItems }, { ...this.selectedNoSugar }, this.isSkip);
      },
      async copyOrderSummary() {
        if (!this.orderSummary?.copy_text) return;
        await copyText(this.orderSummary.copy_text);
        this.copiedSummary = true;
        pushToast('Order summary copied', 'success');
        setTimeout(() => (this.copiedSummary = false), 2000);
      },
      async copyInviteLink() {
        await copyText(this.inviteUrl);
        this.copiedLink = true;
        setTimeout(() => (this.copiedLink = false), 2000);
      },
      dismissSetup() {
        localStorage.setItem(`chai_setup_done_${this.code}`, '1');
        this.setupDismissed = true;
      },
      dismissIntro() {
        localStorage.setItem(`chai_intro_done_${this.code}`, '1');
        this.introDismissed = true;
      },
      async nudgeNonVoters() {
        const remaining = this.totalMembers - this.votedCount;
        const ok = await openConfirm({
          title: 'Nudge people who haven’t voted?',
          description: `Send a reminder email to the ${remaining} member(s) who haven't voted yet.`,
          confirmLabel: 'Send reminder',
        });
        if (!ok) return;
        try {
          const res = await apiFetch(`/api/v1/groups/${this.code}/polls/${this.poll.id}/nudge/`, { method: 'POST' });
          pushToast(`Sent reminder to ${res.nudged} member${res.nudged === 1 ? '' : 's'}`, 'success');
        } catch (e) {
          pushToast(e instanceof ApiError ? e.message : 'Could not send reminders', 'error');
        }
      },
      async adminPost(url, body) {
        try {
          await apiFetch(url, {
            method: 'POST',
            idempotencyKey: `adm-${Date.now()}`,
            body: body ? JSON.stringify(body) : undefined,
          });
          await this.refresh();
          pushToast('Updated!', 'success');
        } catch (e) {
          pushToast(e instanceof ApiError ? e.message : "Couldn't update", 'error');
        }
      },
      async closePoll() {
        const orderedCount = this.members.filter((m) => m.has_voted && !m.is_skip).length;
        const ok = await openConfirm({
          title: 'Close poll & pick who pays?',
          description: `This closes voting and picks today's payer from the ${orderedCount} people who ordered. You can't undo this.`,
          confirmLabel: 'Close poll & pick who pays',
        });
        if (ok) await this.adminPost(`/api/v1/groups/${this.code}/polls/${this.poll.id}/close/`);
      },
      async cancelPoll() {
        const ok = await openConfirm({
          title: "Cancel today's poll?",
          description: 'This cancels the poll for today with no payer or bill.',
          confirmLabel: "Cancel today's poll",
          destructive: true,
        });
        if (ok) await this.adminPost(`/api/v1/groups/${this.code}/polls/${this.poll.id}/skip/`);
      },
      async repickPayer() {
        const payerName = this.state.poll_state?.payer_pick?.name || 'payer';
        const isOffline = this.repickMode === 'paid_offline';
        const ok = await openConfirm({
          title: isOffline ? `Mark ${payerName} paid offline & re-pick?` : 'Re-pick today’s payer?',
          description: isOffline
            ? `${payerName} stays in today's bill split, is marked as already paid in this round, and a different payer will be picked.`
            : 'This updates who pays for today and logs the change.',
          confirmLabel: isOffline ? 'Mark paid & re-pick' : 'Re-pick payer',
        });
        if (ok) {
          await this.adminPost(`/api/v1/groups/${this.code}/polls/${this.poll.id}/repick/`, {
            mode: this.repickMode,
            member_id: this.repickMemberId || null,
            manual_member_id: this.repickMemberId || null,
            offline_date: isOffline ? this.repickOfflineDate || null : null,
            reason: this.repickReason,
          });
        }
      },
      get startAvailableItems() {
        const shops = this.state.available_shops || [];
        const selected = new Set((this.startForm.shopIds || []).map((id) => Number(id)));
        const out = [];
        for (const sh of shops) {
          if (selected.has(Number(sh.id))) {
            for (const it of sh.items || []) out.push(it);
          }
        }
        return out;
      },
      get startEffectiveItemCount() {
        const validIds = new Set(this.startAvailableItems.map((i) => Number(i.id)));
        return (this.startForm.itemIds || []).filter((id) => validIds.has(Number(id))).length;
      },
      isStartShopSelected(shopId) {
        const sid = Number(shopId);
        return (this.startForm.shopIds || []).some((id) => Number(id) === sid);
      },
      isStartItemSelected(itemId) {
        const iid = Number(itemId);
        return (this.startForm.itemIds || []).some((id) => Number(id) === iid);
      },
      toggleStartShop(shopId) {
        const sid = Number(shopId);
        const shops = this.state.available_shops || [];
        const shop = shops.find((s) => Number(s.id) === sid);
        const shopItemIds = (shop?.items || []).map((i) => Number(i.id));
        const currentShops = (this.startForm.shopIds || []).map((id) => Number(id));
        const currentItems = (this.startForm.itemIds || []).map((id) => Number(id));
        if (currentShops.includes(sid)) {
          this.startForm.shopIds = currentShops.filter((id) => id !== sid);
          this.startForm.itemIds = currentItems.filter((id) => !shopItemIds.includes(id));
        } else {
          this.startForm.shopIds = [...currentShops, sid];
          const merged = new Set([...currentItems, ...shopItemIds]);
          this.startForm.itemIds = Array.from(merged);
        }
      },
      selectAllStartShops() {
        const shops = this.state.available_shops || [];
        this.startForm.shopIds = shops.map((s) => Number(s.id));
        const allItems = [];
        for (const sh of shops) {
          for (const it of sh.items || []) allItems.push(Number(it.id));
        }
        this.startForm.itemIds = Array.from(new Set(allItems));
      },
      clearStartShops() {
        this.startForm.shopIds = [];
        this.startForm.itemIds = [];
      },
      toggleStartItem(itemId) {
        const iid = Number(itemId);
        const currentItems = (this.startForm.itemIds || []).map((id) => Number(id));
        if (currentItems.includes(iid)) {
          this.startForm.itemIds = currentItems.filter((id) => id !== iid);
        } else {
          this.startForm.itemIds = [...currentItems, iid];
        }
      },
      openStartModal() {
        const shops = this.state.available_shops || [];
        let defaults = shops.filter((s) => s.is_included).map((s) => Number(s.id));
        if (defaults.length === 0 && shops.length > 0) defaults = [Number(shops[0].id)];
        const defaultItems = [];
        for (const sh of shops) {
          if (defaults.includes(Number(sh.id))) {
            for (const it of sh.items || []) defaultItems.push(Number(it.id));
          }
        }
        this.startForm = {
          name: 'Tea now',
          duration: '60',
          notify: true,
          countsTowardRotation: true,
          shopIds: defaults,
          itemIds: Array.from(new Set(defaultItems)),
        };
        this.startOpen = true;
      },
      async submitStartPoll() {
        const availShops = this.state.available_shops || [];
        if (availShops.length > 0 && this.startForm.shopIds.length === 0) {
          pushToast('Please select at least one shop', 'error');
          return;
        }
        const availItemIds = this.startAvailableItems.map((i) => Number(i.id));
        const chosenItemIds = (this.startForm.itemIds || []).map((id) => Number(id)).filter((id) => availItemIds.includes(id));
        if (availItemIds.length > 0 && chosenItemIds.length === 0) {
          pushToast('Please select at least one item', 'error');
          return;
        }
        // Only send `items` when admin explicitly narrowed down the selected shops' items
        const itemsPayload = (availItemIds.length > 0 && chosenItemIds.length < availItemIds.length)
          ? chosenItemIds
          : [];
        try {
          const res = await apiFetch(`/api/v1/groups/${this.code}/polls/start-now/`, {
            method: 'POST',
            idempotencyKey: `startnow-${this.code}-${Date.now()}`,
            body: JSON.stringify({
              name: this.startForm.name || 'Tea now',
              duration: this.startForm.duration,
              shops: this.startForm.shopIds.map((id) => Number(id)),
              items: itemsPayload,
              notify: this.startForm.notify,
              counts_toward_rotation: this.startForm.countsTowardRotation,
            }),
          });
          this.startOpen = false;
          pushToast('Poll started!', 'success');
          window.location.href = `/groups/${this.code}/?poll=${res.poll_id}`;
        } catch (e) {
          pushToast(e instanceof ApiError ? e.message : 'Could not start poll', 'error');
        }
      },
      get deleteWarningText() {
        const imp = this.state.delete_impact;
        if (!imp) return 'Delete this poll?';
        if (imp.recorded_payments > 0) {
          return `${imp.recorded_payments} payment(s) totalling Rs.${imp.recorded_total} are recorded. Deleting removes this bill from everyone's dues.`;
        }
        if (imp.has_bill) {
          return `This removes the bill and the payer pick for ${imp.payer_name}. Their turn goes back to the rotation.`;
        }
        if (imp.vote_count > 0) {
          return `Delete this poll? ${imp.vote_count} people have voted. Their votes will be removed.`;
        }
        return 'Delete this poll?';
      },
      openDeleteModal() {
        const imp = this.state.delete_impact;
        this.deleteForm = { reason: '', notify: Boolean(imp?.has_bill), confirmText: '' };
        this.deleteOpen = true;
      },
      async submitDeletePoll() {
        try {
          await apiFetch(`/api/v1/polls/${this.poll.id}/`, {
            method: 'DELETE',
            idempotencyKey: `delpoll-${this.poll.id}-${Date.now()}`,
            body: JSON.stringify({
              reason: this.deleteForm.reason,
              notify: this.deleteForm.notify,
              confirm_text: this.deleteForm.confirmText,
            }),
          });
          this.deleteOpen = false;
          pushToast('The owner deleted this poll', 'info');
          window.location.href = `/groups/${this.code}/`;
        } catch (e) {
          pushToast(e instanceof ApiError ? e.message : 'Could not delete poll', 'error');
        }
      },
      async loadDeletedPolls() {
        try {
          const res = await apiFetch(`/api/v1/groups/${this.code}/deleted-polls/`);
          this.deletedPolls = res.deleted_polls || [];
        } catch {
          // ignore
        }
      },
      async restorePoll(pollId) {
        try {
          await apiFetch(`/api/v1/polls/${pollId}/restore/`, {
            method: 'POST',
            idempotencyKey: `restpoll-${pollId}-${Date.now()}`,
          });
          pushToast('Poll restored!', 'success');
          window.location.href = `/groups/${this.code}/?poll=${pollId}`;
        } catch (e) {
          pushToast(e instanceof ApiError ? e.message : 'Could not restore poll', 'error');
        }
      },
      async payAction(url) {
        try {
          await apiFetch(url, { method: 'POST' });
          await this.refresh();
          pushToast('Payment updated!', 'success');
        } catch (e) {
          pushToast(e instanceof ApiError ? e.message : "Couldn't update payment", 'error');
        }
      },
      async addCustomItem() {
        const name = (this.customForm.name || '').trim();
        if (!name || !this.poll) return;
        this.customBusy = true;
        try {
          const res = await apiFetch(`/api/v1/groups/${this.code}/polls/${this.poll.id}/custom-items/`, {
            method: 'POST',
            body: JSON.stringify({
              name,
              quantity: Number(this.customForm.quantity) || 1,
              price: this.customForm.price === '' ? null : this.customForm.price,
            }),
          });
          this.state.poll_state = res.poll_state;
          this.state.my_custom_items = [...(this.state.my_custom_items || []), res.item];
          this.isSkip = false;
          this.customForm = { name: '', quantity: 1, price: '' };
          pushToast('Extra item added!', 'success');
        } catch (e) {
          pushToast(e instanceof ApiError ? e.message : 'Could not add item', 'error');
        } finally {
          this.customBusy = false;
        }
      },
      async removeCustomItem(itemId) {
        if (!this.poll) return;
        try {
          const res = await apiFetch(`/api/v1/groups/${this.code}/polls/${this.poll.id}/custom-items/${itemId}/`, {
            method: 'DELETE',
          });
          this.state.poll_state = res.poll_state;
          this.state.my_custom_items = (this.state.my_custom_items || []).filter((i) => i.id !== itemId);
          pushToast('Extra item removed', 'success');
        } catch (e) {
          pushToast(e instanceof ApiError ? e.message : 'Could not remove item', 'error');
        }
      },
    };
  });
});
