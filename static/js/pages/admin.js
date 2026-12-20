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
      annForm: { title: '', message: '', start_date: '', end_date: '', target_all: true },
      emailForm: { subject: '', body: '', target: 'all' },
      csvText: '',
      csvPreview: null,
      notice: '',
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
                  { label: 'Polls', data: this.data.series.map((s) => s.polls), borderColor: '#4F46E5', tension: 0.25 },
                  { label: 'Signups', data: this.data.series.map((s) => s.signups), borderColor: '#16A34A', tension: 0.25 },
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
        if (url.includes('csv_import') && res?.preview) {
          this.csvPreview = res;
        } else {
          await this.reload(reloadQuery);
        }
        return res;
      },
      exportCsv(url, name) {
        downloadCsvBlob(url, name);
      },
    };
  });
});
