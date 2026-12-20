import { readPageState } from '../ui.js';

document.addEventListener('alpine:init', () => {
  window.Alpine.data('duesPage', () => {
    const init = readPageState();
    return {
      ledger: init.ledger || [],
    };
  });
});
