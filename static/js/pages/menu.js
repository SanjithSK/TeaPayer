import { apiFetch, ApiError } from '../api.js';
import { readPageState, pushToast } from '../ui.js';

document.addEventListener('alpine:init', () => {
  window.Alpine.data('menuPage', () => {
    const init = readPageState();
    return {
      code: init.code,
      tab: 'products',
      scope: 'all',
      defaultShopId: init.default_shop_id,
      shops: init.shops || [],
      items: init.items || [],
      itemName: '',
      itemPrice: '15',
      itemShop: '',
      newShopName: '',
      busy: false,
      get filteredItems() {
        return this.items.filter((i) => (this.scope === 'all' ? true : this.scope === 'common' ? i.is_common : !i.is_common));
      },
      get filteredShops() {
        return this.shops.filter((s) => (this.scope === 'all' ? true : this.scope === 'common' ? s.is_common : !s.is_common));
      },
      async act(body) {
        this.busy = true;
        try {
          const res = await apiFetch(`/api/v1/groups/${this.code}/menu/`, { method: 'POST', body: JSON.stringify(body) });
          this.defaultShopId = res.default_shop_id;
          this.shops = res.shops;
          this.items = res.items;
          pushToast('Menu updated', 'success');
        } catch (e) {
          if (e instanceof ApiError && e.code === 'duplicate_warning') {
            if (window.confirm(e.message)) {
              await this.act({ ...body, confirm_duplicate: true });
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
        await this.act({ action: 'add_item', name: this.itemName, price: this.itemPrice, shop_id: this.itemShop, new_shop_name: this.newShopName });
        this.itemName = '';
        this.newShopName = '';
      },
      overridePrice(it) {
        const p = window.prompt('Enter group price override (blank to reset):', it.override_price || it.price);
        if (p !== null) this.act({ action: 'set_price_override', item_id: it.id, price: p });
      },
    };
  });
});
