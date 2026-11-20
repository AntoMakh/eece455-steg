/* A 3D padlock rendered as ASCII on a canvas: lit, depth-sorted, slowly rotating.
   It tilts toward the pointer and its shackle lifts open on demand. */
(() => {
  "use strict";
  const RAMP = ".,-~:;=!*#$@";
  const CYAN = [63, 216, 255], PINK = [255, 58, 210];

  // Surface points with normals: [x, y, z, nx, ny, nz, part] (part 0 body, 1 shackle)
  function buildPadlock() {
    const pts = [];
    const add = (x, y, z, nx, ny, nz, part) => pts.push(x, y, z, nx, ny, nz, part);
    const W = 1.0, Y0 = -1.25, Y1 = 0.15, D = 0.36, step = 0.024;
    const inKeyhole = (x, y) => (x * x + (y + 0.42) ** 2 < 0.17 ** 2) || (Math.abs(x) < 0.07 && y < -0.42 && y > -0.86);
    for (let x = -W; x <= W; x += step) for (let y = Y0; y <= Y1; y += step) {
      if (!inKeyhole(x, y)) { add(x, y, D, 0, 0, 1, 0); add(x, y, -D, 0, 0, -1, 0); }
    }
    for (let z = -D; z <= D; z += step) for (let y = Y0; y <= Y1; y += step) { add(W, y, z, 1, 0, 0, 0); add(-W, y, z, -1, 0, 0, 0); }
    for (let x = -W; x <= W; x += step) for (let z = -D; z <= D; z += step) { add(x, Y1, z, 0, 1, 0, 0); add(x, Y0, z, 0, -1, 0, 0); }
    // keyhole walls, set back into the body
    for (const face of [1, -1]) for (let a = 0; a < Math.PI * 2; a += 0.06) for (let d = 0; d < 0.2; d += 0.03)
      add(0.17 * Math.cos(a), -0.42 + 0.17 * Math.sin(a), face * (D - d), -Math.cos(a), -Math.sin(a), 0, 0);
    // shackle: half torus plus two legs
    const R = 0.62, r = 0.15;
    for (let t = 0; t <= Math.PI; t += 0.024) for (let p = 0; p < Math.PI * 2; p += 0.16) {
      const cx = R * Math.cos(t), cy = Y1 + R * Math.sin(t);
      const nx = Math.cos(p) * Math.cos(t), ny = Math.cos(p) * Math.sin(t), nz = Math.sin(p);
      add(cx + r * nx, cy + r * ny, r * nz, nx, ny, nz, 1);
    }
    for (const side of [-1, 1]) for (let y = Y1 - 0.25; y <= Y1; y += 0.024) for (let p = 0; p < Math.PI * 2; p += 0.16) {
      const nx = Math.cos(p), nz = Math.sin(p);
      add(side * R + r * nx, y, r * nz, nx, 0, nz, 1);
    }
    return Float32Array.from(pts);
  }

  function create(canvas, {cols = 92, rows = 46, fontSize = 13, interactive = true, binary = true} = {}) {
    const ctx = canvas.getContext("2d");
    const points = buildPadlock();
    const count = points.length / 7;
    let cw = 0, lh = 0, dpr = 1;
    const zbuf = new Float32Array(cols * rows), lum = new Float32Array(cols * rows), part = new Uint8Array(cols * rows);
    const noise = new Uint8Array(cols * rows);
    let angle = 0, clock = 0, tiltX = -0.18, tiltY = 0, targetX = -0.18, targetY = 0, unlock = 0, unlockTarget = 0;
    let running = true, last = 0;

    function resize() {
      dpr = Math.min(2, window.devicePixelRatio || 1);
      ctx.font = `${fontSize}px "Share Tech Mono", monospace`;
      cw = Math.ceil(ctx.measureText("M").width) || Math.round(fontSize * .6);
      lh = Math.round(fontSize * 1.05);
      canvas.width = cols * cw * dpr; canvas.height = rows * lh * dpr;
      canvas.style.aspectRatio = `${cols * cw} / ${rows * lh}`;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.font = `${fontSize}px "Share Tech Mono", monospace`;
      ctx.textBaseline = "top";
    }

    function frame(time) {
      const reduced = window.LackryptHUD?.reducedMotion?.() ?? false;
      const dt = Math.min(64, time - last || 16); last = time;
      if (!reduced) clock += dt;
      angle = 0.25 + Math.sin(clock * 0.00055) * 0.62;   // sway, keeping the keyhole face in view
      tiltX += (targetX - tiltX) * 0.06; tiltY += (targetY - tiltY) * 0.06;
      unlock += (unlockTarget - unlock) * 0.08;

      zbuf.fill(0);
      const ca = Math.cos(angle + tiltY), sa = Math.sin(angle + tiltY), cb = Math.cos(tiltX), sb = Math.sin(tiltX);
      const lift = unlock * 0.46, swing = unlock * 0.55, cs = Math.cos(swing), ss = Math.sin(swing);
      const K = Math.min(cols * 0.72, rows * 1.36), cx = cols / 2, cy = rows / 2 + 1;
      // light from the upper left, slightly in front
      const lx = -0.45, ly = 0.7, lz = 0.55;
      for (let i = 0; i < count; i++) {
        const o = i * 7;
        let x = points[o], y = points[o + 1], z = points[o + 2], nx = points[o + 3], ny = points[o + 4], nz = points[o + 5];
        const p = points[o + 6];
        if (p === 1 && unlock > 0.001) {
          // lift the shackle and swing it around its left leg
          y += lift;
          const px = x + 0.62, pz = z;
          x = px * cs - pz * ss - 0.62; z = px * ss + pz * cs;
          const qx = nx * cs - nz * ss, qz = nx * ss + nz * cs; nx = qx; nz = qz;
        }
        // rotate around Y, then tilt around X
        let rx = x * ca + z * sa, rz = -x * sa + z * ca;
        let ry = y * cb - rz * sb; rz = y * sb + rz * cb;
        let mx = nx * ca + nz * sa, mz = -nx * sa + nz * ca;
        let my = ny * cb - mz * sb; mz = ny * sb + mz * cb;
        const ooz = 1 / (rz + 4.2);
        const sx = Math.floor(cx + K * rx * ooz * 2), sy = Math.floor(cy - K * ry * ooz);
        if (sx < 0 || sx >= cols || sy < 0 || sy >= rows) continue;
        const k = sy * cols + sx;
        if (ooz > zbuf[k]) {
          zbuf[k] = ooz;
          lum[k] = mx * lx + my * ly - mz * lz;   // the camera looks along +z
          part[k] = p;
        }
      }

      ctx.clearRect(0, 0, cols * cw, rows * lh);
      if (binary && !reduced && Math.random() < .5) for (let n = 0; n < 24; n++) noise[(Math.random() * noise.length) | 0] = Math.random() < .5 ? 48 : 49;
      for (let row = 0; row < rows; row++) for (let col = 0; col < cols; col++) {
        const k = row * cols + col, x = col * cw, y = row * lh;
        if (zbuf[k] > 0) {
          const L = Math.max(0, Math.min(1, (lum[k] + 0.35) / 1.35));
          const ch = RAMP[Math.min(RAMP.length - 1, Math.floor(L * RAMP.length))];
          const [r, g, b] = part[k] === 1 ? PINK : CYAN;
          ctx.fillStyle = `rgba(${r},${g},${b},${0.42 + L * 0.58})`;
          ctx.fillText(ch, x, y);
        } else if (binary && noise[k]) {
          ctx.fillStyle = "rgba(63,216,255,.10)";
          ctx.fillText(String.fromCharCode(noise[k]), x, y);
        }
      }
      if (running) requestAnimationFrame(frame);
    }

    if (interactive) {
      window.addEventListener("pointermove", event => {
        const rect = canvas.getBoundingClientRect();
        const dx = (event.clientX - (rect.left + rect.width / 2)) / window.innerWidth;
        const dy = (event.clientY - (rect.top + rect.height / 2)) / window.innerHeight;
        targetY = dx * 0.9; targetX = -0.18 + dy * 0.6;
      }, {passive: true});
    }
    const visibility = new IntersectionObserver(entries => {
      const visible = entries[0].isIntersecting;
      if (visible && !running) { running = true; requestAnimationFrame(frame); }
      else if (!visible) running = false;
    });
    visibility.observe(canvas);
    resize();
    document.fonts?.ready.then(resize);
    requestAnimationFrame(frame);
    return { setUnlocked(on) { unlockTarget = on ? 1 : 0; } };
  }

  window.LackryptASCII = { create };
})();
