import { apiFetch, ApiError } from '../api.js';
import { readPageState, pushToast, openConfirm } from '../ui.js';

document.addEventListener('alpine:init', () => {
  window.Alpine.data('menuPage', () => {
    const init = readPageState();
    return {
      code: init.code,
      isOwner: Boolean(init.is_owner),
      tab: 'products',
      scope: 'all',
      search: '',
      defaultShopId: init.default_shop_id,
      shops: init.shops || [],
      items: init.items || [],
      itemName: '',
      itemPrice: '15',
      itemCategory: 'tea',
      itemShop: '',
      newShopName: '',
      newShopOnlyName: '',
      newShopNote: '',
      editingPriceId: null,
      editingPriceVal: '',
      editItemModal: null,
      editItemForm: { name: '', price: '', category: 'tea', active: true },
      editShopModal: null,
      editShopForm: { name: '', note: '' },
      busy: false,
      get pinnedShopName() {
        if (!this.defaultShopId) return '';
        return this.shops.find((s) => s.id === this.defaultShopId)?.name || '';
      },
      get filteredItems() {
        const q = this.search.trim().toLowerCase();
        return this.items.filter((i) => {
          const scopeOk = this.scope === 'all' ? true : this.scope === 'common' ? i.is_common : !i.is_common;
          const qOk = !q || i.name.toLowerCase().includes(q) || i.shop_name.toLowerCase().includes(q);
          return scopeOk && qOk;
        });
      },
      get filteredShops() {
        return this.shops.filter((s) => (this.scope === 'all' ? true : this.scope === 'common' ? s.is_common : !s.is_common));
      },
      async act(body, toastMsg = 'Menu updated', undoOpts = null) {
        this.busy = true;
        try {
          const res = await apiFetch(`/api/v1/groups/${this.code}/menu/`, { method: 'POST', body: JSON.stringify(body) });
          this.defaultShopId = res.default_shop_id;
          this.shops = res.shops;
          this.items = res.items;
          pushToast(toastMsg, 'success', undoOpts || {});
        } catch (e) {
          if (e instanceof ApiError && e.code === 'duplicate_warning') {
            if (window.confirm(e.message)) {
              await this.act({ ...body, confirm_duplicate: true }, toastMsg);
              return;
            }
          } else {
            pushToast(e instanceof ApiError ? e.message : "Couldn't update menu", 'error');
          }
        } finally {
          this.busy = false;
        }
      },
      async addItem() {
        await this.act({
          action: 'add_item',
          name: this.itemName,
          price: this.itemPrice,
          category: this.itemCategory,
          shop_id: this.itemShop,
          new_shop_name: this.newShopName,
        });
        this.itemName = '';
        this.newShopName = '';
      },
      async createShop() {
        await this.act({ action: 'create_shop', name: this.newShopOnlyName, note: this.newShopNote });
        this.newShopOnlyName = '';
        this.newShopNote = '';
      },
      openEditShop(sh) {
        this.editShopModal = sh;
        this.editShopForm = { name: sh.name, note: sh.note || '' };
      },
      async submitEditShop() {
        await this.act({ action: 'edit_shop', shop_id: this.editShopModal.id, ...this.editShopForm });
        this.editShopModal = null;
      },
      async deleteShop(sh) {
        const ok = await openConfirm({
          title: `Delete ${sh.name}?`,
          description: 'This hides the shop from future polls. Past bills stay saved.',
          confirmLabel: 'Delete shop',
          destructive: true,
        });
        if (ok) await this.act({ action: 'delete_shop', shop_id: sh.id });
      },
      startInlinePrice(it) {
        this.editingPriceId = it.id;
        this.editingPriceVal = it.price;
      },
      async saveInlinePrice(it) {
        const oldPrice = it.price;
        const newPrice = this.editingPriceVal;
        this.editingPriceId = null;
        await this.act(
          { action: 'update_price', item_id: it.id, price: newPrice },
          `Price updated to Rs.${newPrice}`,
          {
            actionLabel: 'Undo',
            onAction: () => this.act({ action: 'update_price', item_id: it.id, price: oldPrice }, `Price restored to Rs.${oldPrice}`),
          }
        );
      },
      openEditItem(it) {
        this.editItemModal = it;
        this.editItemForm = { name: it.name, price: it.price, category: it.category || 'tea', active: it.active };
      },
      async submitEditItem() {
        await this.act({ action: 'edit_item', item_id: this.editItemModal.id, ...this.editItemForm });
        this.editItemModal = null;
      },
      overridePrice(it) {
        const p = window.prompt('Enter group price override (blank to reset):', it.override_price || it.price);
        if (p !== null) this.act({ action: 'set_price_override', item_id: it.id, price: p });
      },
    };
  });
});
