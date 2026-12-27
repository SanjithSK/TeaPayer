export function drawWheelCanvas(canvas, candidates, angleDeg) {
  if (!canvas || !candidates || !candidates.length) return;
  const ctx = canvas.getContext('2d');
  const size = canvas.width;
  const cx = size / 2;
  const cy = size / 2;
  const r = cx - 12;
  const colors = ['#E2672B', '#F2B33D', '#2F7D5B', '#7A4A2B', '#C0392B', '#D97706'];
  const n = candidates.length;
  const slice = (Math.PI * 2) / n;

  ctx.clearRect(0, 0, size, size);

  // Outer ring
  ctx.beginPath();
  ctx.arc(cx, cy, r + 5, 0, Math.PI * 2);
  ctx.fillStyle = '#2B1A10';
  ctx.fill();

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
    const bg = colors[i % colors.length];
    ctx.fillStyle = bg;
    ctx.fill();
    ctx.lineWidth = 2.5;
    ctx.strokeStyle = '#FFF8EC';
    ctx.stroke();

    ctx.save();
    ctx.rotate(start + slice / 2);
    ctx.textAlign = 'right';
    ctx.fillStyle = bg === '#F2B33D' ? '#2B1A10' : '#FFF8EC';
    ctx.font = 'bold 14px "DM Sans", sans-serif';
    const raw = candidates[i].name || '?';
    const label = raw.length > 13 ? raw.slice(0, 12) + '…' : raw;
    ctx.fillText(label, r - 14, 5);
    ctx.restore();
  }

  // Center cap
  ctx.beginPath();
  ctx.arc(0, 0, 18, 0, Math.PI * 2);
  ctx.fillStyle = '#FFF8EC';
  ctx.fill();
  ctx.lineWidth = 3;
  ctx.strokeStyle = '#2B1A10';
  ctx.stroke();

  ctx.restore();

  // Top pointer triangle
  ctx.beginPath();
  ctx.moveTo(cx - 11, 2);
  ctx.lineTo(cx + 11, 2);
  ctx.lineTo(cx, 22);
  ctx.closePath();
  ctx.fillStyle = '#2B1A10';
  ctx.fill();
  ctx.lineWidth = 2;
  ctx.strokeStyle = '#FFF8EC';
  ctx.stroke();
}

export function animateSpinner(canvasId, spinnerData, { onDone } = {}) {
  const canvas = document.getElementById(canvasId);
  if (!canvas || !spinnerData || !spinnerData.candidates?.length) {
    onDone?.();
    return;
  }
  const n = spinnerData.candidates.length;
  const sliceDeg = 360 / n;
  const winnerIdx = Number(spinnerData.winner_index || 0);
  const extraRotations = Number(spinnerData.extra_rotations || 5);
  const offset = Number(spinnerData.slice_offset || 0.5);
  const targetAngle = 360 * extraRotations - (winnerIdx * sliceDeg + sliceDeg * offset);
  const duration = Number(spinnerData.duration_ms || 4200);
  const prefersReduced = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  if (prefersReduced) {
    drawWheelCanvas(canvas, spinnerData.candidates, targetAngle);
    onDone?.();
    return;
  }

  const start = performance.now();
  const tick = (now) => {
    const p = Math.min(1, (now - start) / duration);
    // Smooth ease-out quart
    const eased = 1 - Math.pow(1 - p, 4);
    drawWheelCanvas(canvas, spinnerData.candidates, targetAngle * eased);
    if (p < 1) {
      requestAnimationFrame(tick);
    } else {
      onDone?.();
    }
  };
  requestAnimationFrame(tick);
}
