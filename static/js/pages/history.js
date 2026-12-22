import { downloadCsvBlob } from '../api.js';
import { readPageState, pushToast } from '../ui.js';

document.addEventListener('alpine:init', () => {
  window.Alpine.data('historyPage', () => {
    const init = readPageState();
    return {
      code: init.code,
      isOwner: Boolean(init.is_owner),
      bills: init.bills || [],
      exportCsv() {
        downloadCsvBlob(`/api/v1/groups/${this.code}/history/?export=csv`, `chairound-${this.code}-bills.csv`)
          .catch(() => pushToast('Export failed', 'error'));
      },
    };
  });
});
