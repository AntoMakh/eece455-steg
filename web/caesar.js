/* Caesar: Lackrypt's scripted helper (not an AI). Idle animations and a quick menu. */
(() => {
  "use strict";
  const CYAN = "#3fd8ff", MAGENTA = "#ff3ad2", RED = "#ff5470";
  const GX = 76, GY = 108, CELL = 8;
  const LEAF = "M0 0 C6 -5.6 16 -6 25 0 C16 6 6 5.6 0 0 Z";

  const px = (cells, color, dx = 0) => cells.map(([c, r]) =>
    `<rect x="${GX + (c + dx) * CELL + .6}" y="${GY + r * CELL + .6}" width="${CELL - 1.2}" height="${CELL - 1.2}" rx="1.2" fill="${color}"/>`).join("");
  const bar = (c, r0, r1) => Array.from({length: r1 - r0 + 1}, (_, i) => [c, r0 + i]);
  const EYES = {
    idle: dx => px([...bar(3, 1, 4), ...bar(8, 1, 4)], CYAN, dx),
    blink: () => px([[2, 3], [3, 3], [4, 3], [7, 3], [8, 3], [9, 3]], CYAN),
    happy: () => px([[2, 3], [3, 2], [4, 3], [7, 3], [8, 2], [9, 3]], CYAN),
    focused: () => px([[1, 0], [2, 0], [3, 1], [4, 1], [10, 0], [9, 0], [8, 1], [7, 1], ...bar(3, 2, 5), ...bar(8, 2, 5)], CYAN),
    working: () => px([...bar(3, 2, 3), ...bar(8, 2, 3)], MAGENTA) +
      `<rect x="66" y="128" width="108" height="3" fill="${MAGENTA}" opacity=".9"><animate attributeName="y" values="104;158;104" dur="1.4s" repeatCount="indefinite"/></rect>`,
    error: () => `<g stroke="${RED}" stroke-width="5" fill="none" stroke-linecap="round"><circle cx="120" cy="132" r="17"/><line x1="108" y1="144" x2="132" y2="120"/></g>`,
    confused: () => px([[2, 2], [4, 2], [3, 3], [2, 4], [4, 4], [7, 2], [9, 2], [8, 3], [7, 4], [9, 4]], RED),
  };

  function leaf(x, y, angle, size) {
    return `<g transform="translate(${x.toFixed(1)} ${y.toFixed(1)}) rotate(${angle.toFixed(1)}) scale(${size})">
      <path d="${LEAF}" fill="url(#caesarLeaf)" stroke="#ffe08a" stroke-width="1.7"/><path d="M2.5 0 L21 0" stroke="#fff1c4" stroke-width="1" opacity=".9"/></g>`;
  }
  function sprig() {
    const R = 67, C = [104, 132], rad = d => d * Math.PI / 180;
    const at = p => [C[0] - R * Math.cos(rad(p)), C[1] - R * Math.sin(rad(p))];
    const tan = p => Math.atan2(-Math.cos(rad(p)), Math.sin(rad(p))) * 180 / Math.PI;
    const [x0, y0] = at(8), [x1, y1] = at(74);
    let out = `<path d="M${x0.toFixed(1)} ${y0.toFixed(1)} A67 67 0 0 1 ${x1.toFixed(1)} ${y1.toFixed(1)}" fill="none" stroke="#ffd76a" stroke-width="2"/>`;
    for (const p of [18, 34, 50, 64]) { const [x, y] = at(p); out += leaf(x, y, tan(p) - 38, .95) + leaf(x, y, tan(p) + 30, .8); }
    return out + leaf(x1, y1, tan(74) + 4, 1);
  }
  const glint = (x, y, r) => `<path class="caesar-sparkle" d="M${x} ${y - r} L${x + r * .25} ${y - r * .25} L${x + r} ${y} L${x + r * .25} ${y + r * .25} L${x} ${y + r} L${x - r * .25} ${y + r * .25} L${x - r} ${y} L${x - r * .25} ${y - r * .25} Z" fill="#fff8de"/>`;

  function robotSVG() {
    const s = sprig();
    return `<svg viewBox="0 0 240 228" aria-hidden="true">
      <defs>
        <linearGradient id="caesarLeaf" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#ffd76a" stop-opacity=".65"/><stop offset="1" stop-color="#ffd76a" stop-opacity=".22"/></linearGradient>
        <filter id="caesarCrownGlow" x="-60%" y="-60%" width="220%" height="220%">
          <feGaussianBlur in="SourceGraphic" stdDeviation="9" result="halo"/>
          <feColorMatrix in="halo" type="matrix" values="1 0 0 0 .05  0 .85 0 0 .02  0 0 .35 0 0  0 0 0 1.7 0" result="warm"/>
          <feGaussianBlur in="SourceGraphic" stdDeviation="2.2" result="tight"/>
          <feMerge><feMergeNode in="warm"/><feMergeNode in="tight"/><feMergeNode in="tight"/><feMergeNode in="SourceGraphic"/></feMerge>
        </filter>
        <filter id="caesarShellGlow" x="-40%" y="-40%" width="180%" height="180%">
          <feGaussianBlur stdDeviation="5" result="w"/><feGaussianBlur in="SourceGraphic" stdDeviation="1.8" result="t"/>
          <feMerge><feMergeNode in="w"/><feMergeNode in="t"/><feMergeNode in="SourceGraphic"/></feMerge>
        </filter>
      </defs>
      <rect x="44" y="72" width="152" height="126" rx="60" fill="#04050a"/>
      <rect x="44" y="72" width="152" height="126" rx="60" fill="${CYAN}" fill-opacity=".08"/>
      <rect x="44" y="72" width="152" height="126" rx="60" fill="none" stroke="${CYAN}" stroke-width="4" filter="url(#caesarShellGlow)"/>
      <path d="M66 112 Q72 86 104 80" fill="none" stroke="#fff" stroke-opacity=".6" stroke-width="3.5" stroke-linecap="round"/>
      <rect x="64" y="100" width="112" height="64" rx="22" fill="#010103" stroke="${CYAN}" stroke-width="2.4"/>
      <g class="caesar-eyes" filter="url(#caesarShellGlow)">${EYES.idle(0)}</g>
      <g class="caesar-crown" filter="url(#caesarCrownGlow)">${s}<g transform="translate(240 0) scale(-1 1)">${s}</g></g>
      <g filter="url(#caesarCrownGlow)">${glint(52, 66, 8)}${glint(194, 82, 6)}${glint(70, 46, 4)}</g>
    </svg>`;
  }

  /* ------------------------------------------------------------ widget */
  const dock = document.createElement("div");
  dock.className = "caesar-dock";
  dock.innerHTML = `<div class="caesar-bubble" id="caesar-bubble" role="dialog" aria-label="Caesar" hidden></div>
    <button class="caesar-button" type="button" aria-haspopup="dialog" aria-expanded="false" aria-controls="caesar-bubble"
      aria-label="Caesar, your guide. Open his menu."><span class="caesar-float">${robotSVG()}</span><span class="shadow" aria-hidden="true"></span></button>`;
  document.body.append(dock);
  const button = dock.querySelector(".caesar-button"), bubble = dock.querySelector(".caesar-bubble");
  const eyes = dock.querySelector(".caesar-eyes");
  let expression = "idle", locked = false;

  function setExpression(name, dx = 0) {
    expression = name;
    eyes.innerHTML = (EYES[name] || EYES.idle)(dx);
  }

  // Idle life: blink every few seconds, glance left or right now and then.
  function idleLoop() {
    const wait = 2600 + Math.random() * 3200;
    setTimeout(() => {
      if (!locked && expression === "idle" && !window.LackryptHUD?.reducedMotion()) {
        if (Math.random() < .28) {
          const dx = Math.random() < .5 ? -1 : 1;
          eyes.innerHTML = EYES.idle(dx);
          setTimeout(() => { if (expression === "idle" && !locked) eyes.innerHTML = EYES.idle(0); }, 900);
        } else {
          eyes.innerHTML = EYES.blink();
          setTimeout(() => { if (expression === "idle" && !locked) eyes.innerHTML = EYES.idle(0); }, 140);
        }
      }
      idleLoop();
    }, wait);
  }
  idleLoop();

  button.addEventListener("mouseenter", () => { if (!locked) setExpression("happy"); });
  button.addEventListener("mouseleave", () => { if (!locked) setExpression("idle"); });

  const PUBLIC = ["landing", "auth"].includes(document.body.dataset.page);
  const MENU = PUBLIC ? [
    ["Create an account", "/login?mode=register", "01"],
    ["Sign in", "/login", "02"],
    ["How Lackrypt works", "/#how", "03"],
    ["The five hiding methods", "/#methods", "04"],
  ] : [
    ["Learn how hiding works", "#learn", "01"],
    ["Hide a message", "#studio", "02"],
    ["Reveal a message", "#studio/reveal", "03"],
    ["Chat and send images", "#chats", "04"],
    ["Check an image for secrets", "#analyze", "05"],
  ];
  function openMenu() {
    bubble.innerHTML = `<p><b>Khoor!</b> That's "hello", shifted by 3. What do you need?</p><div class="caesar-menu"></div>`;
    const menu = bubble.querySelector(".caesar-menu");
    for (const [label, hash, n] of MENU) {
      const link = document.createElement("a");
      link.href = hash;
      link.innerHTML = `${label}<span>${n}</span>`;
      link.addEventListener("click", () => close());
      menu.append(link);
    }
    show();
  }
  function show() {
    bubble.hidden = false;
    button.setAttribute("aria-expanded", "true");
  }
  function close() {
    bubble.hidden = true;
    button.setAttribute("aria-expanded", "false");
    locked = false;
    setExpression("idle");
  }
  button.addEventListener("click", () => (bubble.hidden ? openMenu() : close()));
  document.addEventListener("keydown", event => { if (event.key === "Escape" && !bubble.hidden) { close(); button.focus(); } });
  document.addEventListener("click", event => { if (!bubble.hidden && !dock.contains(event.target)) close(); });

  // Other scripts can make Caesar speak or react: Caesar.say("…", "working")
  window.Caesar = {
    setExpression,
    say(html, mood = "happy", {hold = 0} = {}) {
      bubble.innerHTML = `<p>${html}</p>`;
      locked = true;
      setExpression(mood);
      show();
      if (hold) setTimeout(close, hold);
    },
    close,
    svg: robotSVG,
  };
})();
