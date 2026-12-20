import { apiFetch, ApiError } from '../api.js';
import { readPageState, pushToast, copyText, formatTime12h, formatRelativeDeadline } from '../ui.js';

document.addEventListener('alpine:init', () => {
  window.Alpine.data('homePage', () => {
    const init = readPageState();
    return {
      announcements: init.announcements || [],
      pollCards: init.poll_cards || [],
      groups: init.groups || [],
      showCreate: false,
      groupName: 'Office Tea',
      inviteCode: init.prefill_join || '',
      copiedCode: null,
      busy: false,
      cardState(card) {
        const deadline = formatRelativeDeadline(card.closes_at);
        const close12 = formatTime12h(card.closes_at);
        const voted = card.voted_count ?? 0;
        const total = card.total_members ?? 0;

        if (card.status === 'open') {
          if (!card.my_vote) {
            return {
              headline: `Tea time! ${deadline.charAt(0).toUpperCase() + deadline.slice(1)}`,
              sub: `${card.shop_name} · Closes at ${close12}`,
              ctaLabel: 'Vote now',
              ctaClass: 'retro-btn-primary',
            };
          }
          const orderText = card.my_vote.is_skip
            ? 'You picked Not today'
            : card.my_vote.item_name?.includes('×')
            ? `You ordered ${card.my_vote.item_name}`
            : `You ordered ${card.my_vote.quantity} ${card.my_vote.item_name}`;
          return {
            headline: `${orderText}. Waiting for others (${voted} of ${total} voted)`,
            sub: `Closes at ${close12}`,
            ctaLabel: 'Change order',
            ctaClass: 'retro-btn-alt',
          };
        }
        if (card.status === 'closed' && !card.payer) {
          return { headline: "Picking today's payer...", sub: 'Waiting for the spin result', ctaLabel: 'View poll', ctaClass: 'retro-btn-teal' };
        }
        if (card.all_settled) {
          return { headline: 'All done for today', sub: `Next poll: tomorrow${card.payer ? ` · ${card.payer.name} paid` : ''}`, ctaLabel: 'View summary', ctaClass: 'retro-btn-alt' };
        }
        if (card.payer && card.my_bill) {
          if (card.my_bill.is_payer) {
            return { headline: "You're paying today!", sub: 'Collect shares from your group', ctaLabel: 'Open checklist', ctaClass: 'retro-btn-teal' };
          }
          return {
            headline: `${card.payer.name} pays today. You owe Rs.${card.my_bill.amount}`,
            sub: card.my_bill.payment_status === 'pending' ? 'Tap to pay with UPI or mark paid' : `Status: ${card.my_bill.payment_status}`,
            ctaLabel: card.my_bill.payment_status === 'pending' ? 'Pay now' : 'View bill',
            ctaClass: 'retro-btn-mustard',
          };
        }
        return { headline: card.payer ? `${card.payer.name} pays today` : 'Poll closed', sub: card.shop_name, ctaLabel: 'View details', ctaClass: 'retro-btn-teal' };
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
      async copyCode(code) {
        try {
          await copyText(code);
          this.copiedCode = code;
          setTimeout(() => (this.copiedCode = null), 2000);
        } catch {
          pushToast('Could not copy code', 'error');
        }
      },
    };
  });
});
