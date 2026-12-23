import { apiFetch, downloadCsvBlob } from '../api.js';
import { readPageState } from '../ui.js';

window.chaiAdminLogout = async () => {
  await apiFetch('/api/v1/auth/logout/', { method: 'POST' });
  window.location.href = '/login/';
};

document.addEventListener('alpine:init', () => {
  window.Alpine.data('adminPanel', () => {
    const init = readPageState();
    return {
      section: init.section || 'overview',
      data: init.payload || {},
      q: '',
      shopForm: { name: '', city_area: '' },
      itemForm: { shop_id: '', name: '', category: 'tea', price: '15' },
      editUser: null,
      editShop: null,
      editItem: null,
      notice: '',
      get usersList() {
        return Array.isArray(this.data) ? this.data : (this.data.users || []);
      },
      get groupsList() {
        return Array.isArray(this.data) ? this.data : (this.data.groups || []);
      },
      get suggestionsList() {
        return Array.isArray(this.data) ? this.data : (this.data.suggestions || []);
      },
      get pollsList() {
        return Array.isArray(this.data) ? this.data : (this.data.polls || []);
      },
      get allShops() {
        return [...(this.data.shops || []), ...(this.data.private_shops || [])];
      },
      init() {
        if (this.section === 'overview' && this.data.series && window.Chart) {
          this.$nextTick(() => {
            const ctx = document.getElementById('sa-overview-chart');
            if (!ctx) return;
            new window.Chart(ctx, {
              type: 'line',
              data: {
                labels: this.data.series.map((s) => s.date),
                datasets: [
                  { label: 'Polls', data: this.data.series.map((s) => s.polls), borderColor: '#7A4A2B', tension: 0.25 },
                  { label: 'Signups', data: this.data.series.map((s) => s.signups), borderColor: '#2F7D5B', tension: 0.25 },
                ],
              },
              options: { responsive: true, plugins: { legend: { position: 'bottom' } } },
            });
          });
        }
      },
      async reload(extraQuery = '') {
        const epMap = {
          overview: '/api/v1/superadmin/overview/',
          users: '/api/v1/superadmin/users/',
          groups: '/api/v1/superadmin/groups/',
          catalog: '/api/v1/superadmin/catalog/',
          suggestions: '/api/v1/superadmin/suggestions/',
          polls: '/api/v1/superadmin/polls/',
          analytics: '/api/v1/superadmin/analytics/',
          communication: '/api/v1/superadmin/communication/',
          health: '/api/v1/superadmin/health/',
          audit: '/api/v1/superadmin/audit/',
        };
        const url = epMap[this.section];
        if (!url) return;
        this.data = await apiFetch(`${url}${extraQuery}`);
      },
      async post(url, body, reloadQuery = '') {
        const res = await apiFetch(url, { method: 'POST', body: JSON.stringify(body) });
        this.notice = 'Saved!';
        setTimeout(() => (this.notice = ''), 2500);
        await this.reload(reloadQuery);
        return res;
      },
      async openEditUser(u) {
        const detail = await apiFetch(`/api/v1/superadmin/users/${u.id}/`);
        this.editUser = { id: detail.id, name: detail.name, email: detail.email, upi_id: detail.upi_id || '', is_active: detail.is_active };
      },
      async saveUser() {
        await this.post(`/api/v1/superadmin/users/${this.editUser.id}/`, { action: 'edit_user', ...this.editUser });
        this.editUser = null;
      },
      openEditShop(s) {
        this.editShop = { shop_id: s.id, name: s.name, city_area: s.city_area || '', active: s.active };
      },
      async saveShop() {
        await this.post('/api/v1/superadmin/catalog/', { action: 'edit_shop', ...this.editShop });
        this.editShop = null;
      },
      openEditItem(it) {
        this.editItem = { item_id: it.id, name: it.name, price: it.price, category: it.category || 'tea', active: it.active };
      },
      async saveItem() {
        await this.post('/api/v1/superadmin/catalog/', { action: 'edit_item', ...this.editItem });
        this.editItem = null;
      },
      exportCsv(url, name) {
        downloadCsvBlob(url, name);
      },
    };
  });
});
