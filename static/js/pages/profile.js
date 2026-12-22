import { apiFetch, ApiError } from '../api.js';
import { readPageState, pushToast, openConfirm } from '../ui.js';

document.addEventListener('alpine:init', () => {
  window.Alpine.data('profilePage', () => {
    const init = readPageState();
    return {
      display_name: init.display_name || '',
      upi_id: init.upi_id || '',
      avatarUrl: init.avatar_url_256 || init.avatar_url || '',
      initials: init.initials || (init.display_name || 'C').slice(0, 1).toUpperCase(),
      avatarBg: init.avatar_bg || '#7A4A2B',
      avatarFg: init.avatar_fg || '#FFFFFF',
      email_poll_opened: init.email_poll_opened ?? true,
      email_poll_reminder: init.email_poll_reminder ?? true,
      email_payer_picked: init.email_payer_picked ?? true,
      email_bill_reminder: init.email_bill_reminder ?? true,
      cropOpen: false,
      zoom: 1,
      _img: null,
      busy: false,
      error: '',
      onFilePicked(e) {
        const file = e.target.files?.[0];
        if (!file) return;
        const reader = new FileReader();
        reader.onload = () => {
          const img = new Image();
          img.onload = () => {
            this._img = img;
            this.zoom = 1;
            this.cropOpen = true;
            this.$nextTick(() => this.drawCrop());
          };
          img.src = reader.result;
        };
        reader.readAsDataURL(file);
        e.target.value = '';
      },
      drawCrop() {
        const canvas = document.getElementById('avatar-crop-canvas');
        if (!canvas || !this._img) return;
        const ctx = canvas.getContext('2d');
        const size = canvas.width;
        ctx.clearRect(0, 0, size, size);
        const img = this._img;
        const scale = Math.max(size / img.width, size / img.height) * Number(this.zoom);
        const w = img.width * scale;
        const h = img.height * scale;
        ctx.drawImage(img, (size - w) / 2, (size - h) / 2, w, h);
      },
      async uploadCropped() {
        const canvas = document.getElementById('avatar-crop-canvas');
        if (!canvas) return;
        this.busy = true;
        canvas.toBlob(async (blob) => {
          try {
            const fd = new FormData();
            fd.append('avatar', blob, 'avatar.webp');
            const res = await apiFetch('/api/v1/me/avatar/', { method: 'POST', body: fd });
            this.avatarUrl = res.avatar_url_256 || res.avatar_url;
            const hdr = document.querySelector('.avatar-btn');
            if (hdr && res.avatar_url) {
              hdr.innerHTML = `<img src="${res.avatar_url}" alt="Avatar" class="avatar-img" width="44" height="44" style="width:100%;height:100%;border:0" />`;
            }
            this.cropOpen = false;
            pushToast('Photo updated', 'success');
          } catch (err) {
            pushToast(err instanceof ApiError ? err.message : 'Upload failed', 'error');
          } finally {
            this.busy = false;
          }
        }, 'image/webp', 0.88);
      },
      async removePhoto() {
        try {
          const res = await apiFetch('/api/v1/me/avatar/', { method: 'DELETE' });
          this.avatarUrl = '';
          this.initials = res.initials;
          pushToast('Photo removed', 'success');
        } catch (err) {
          pushToast(err instanceof ApiError ? err.message : 'Failed', 'error');
        }
      },
      async save() {
        this.busy = true;
        this.error = '';
        try {
          await apiFetch('/api/v1/auth/profile/', {
            method: 'PATCH',
            body: JSON.stringify({
              display_name: this.display_name,
              upi_id: this.upi_id,
              email_poll_opened: this.email_poll_opened,
              email_poll_reminder: this.email_poll_reminder,
              email_payer_picked: this.email_payer_picked,
              email_bill_reminder: this.email_bill_reminder,
            }),
          });
          pushToast('Profile saved', 'success');
        } catch (e) {
          this.error = e instanceof ApiError ? e.message : "Couldn't save profile";
          pushToast(this.error, 'error');
        } finally {
          this.busy = false;
        }
      },
      async deleteAccount() {
        const ok = await openConfirm({
          title: 'Delete your account?',
          description: 'Your name will be anonymized in past bills and you will be signed out.',
          confirmLabel: 'Delete my account',
          destructive: true,
        });
        if (!ok) return;
        try {
          await apiFetch('/api/v1/auth/profile/', { method: 'DELETE' });
          window.location.href = '/login/';
        } catch (e) {
          pushToast(e instanceof ApiError ? e.message : 'Could not delete account', 'error');
        }
      },
    };
  });
});
