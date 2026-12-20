import { readPageState } from '../ui.js';

document.addEventListener('alpine:init', () => {
  window.Alpine.data('turnsPage', () => {
    const init = readPageState();
    return {
      cycleNumber: init.cycle_number || 1,
      entries: init.entries || [],
      allTime: init.all_time || [],
      showHelp: false,
    };
  });
});
