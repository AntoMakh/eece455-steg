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
    encrypt: () => `<text x="120" y="126" text-anchor="middle" font-family="Share Tech Mono, monospace" font-size="15" fill="${CYAN}" opacity=".5" letter-spacing="2">HELLO</text>` +
      `<text x="120" y="151" text-anchor="middle" font-family="Share Tech Mono, monospace" font-size="18" fill="${MAGENTA}" letter-spacing="2">KHOOR</text>`,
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
  const PUBLIC_MENU = [
    ["Create an account", "/login?mode=register", "01"],
    ["Sign in", "/login", "02"],
    ["How Lackrypt works", "/#how", "03"],
    ["The five hiding methods", "/#methods", "04"],
  ];
  const PLACES = [["Learn", "#learn"], ["Studio · Hide", "#studio"], ["Studio · Reveal", "#studio/reveal"], ["Chats", "#chats"], ["Gallery", "#gallery"], ["Analyze", "#analyze"]];
  const ANSWERS = {
    "What's a recovery key?": "A random 32-byte secret Lackrypt makes for each message. The image alone gives nothing away. Whoever holds the key can decrypt the message, so send it in a separate message.",
    "Which method should I pick?": "<b>Diffusion</b> is hardest to detect but holds 23 bytes. <b>Layered</b> holds 129. <b>Fourier</b> and <b>LSB</b> use your own picture, and <b>Text</b> hides inside a sentence.",
    "Why send the key separately?": "If the image and key travel together, anyone who intercepts one message has both. Splitting them is the whole point of a covert channel.",
    "Can someone detect my message?": "Without the key, analysts look for statistical fingerprints. LSB leaves some, diffusion leaves almost none. Try the <a href=\"#analyze\">Analyze</a> page on your own images.",
  };
  let wizard = false, sayToken = 0, mode = "closed";   // closed | say | menu
  const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
  const $ = id => document.getElementById(id);
  const esc = text => String(text).replace(/[&<>"]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));

  function panel(markup, wide = true) {
    sayToken++;
    mode = "menu";
    bubble.classList.toggle("wide", wide);
    bubble.innerHTML = markup;
    show();
    window.LackryptHUD?.upgradeAll(bubble);
    bubble.querySelector("input, textarea, button")?.focus({preventScroll: true});
  }
  function menuButton(label, n, action) {
    const b = document.createElement("button");
    b.type = "button";
    b.innerHTML = `${label}<span>${n}</span>`;
    b.addEventListener("click", action);
    return b;
  }

  function openMenu() {
    wizard = false;
    sayToken++;
    mode = "menu";
    bubble.classList.remove("wide");
    bubble.innerHTML = `<p><b>Khoor!</b> That's "hello", shifted by 3. What do you need?</p><div class="caesar-menu"></div>`;
    const menu = bubble.querySelector(".caesar-menu");
    if (PUBLIC) {
      for (const [label, href, n] of PUBLIC_MENU) {
        const link = document.createElement("a");
        link.href = href; link.innerHTML = `${label}<span>${n}</span>`;
        link.addEventListener("click", () => close());
        menu.append(link);
      }
    } else {
      menu.append(
        menuButton("Hide a message for me", "01", hideStart),
        menuButton("Reveal a message for me", "02", revealStart),
        menuButton("Take the tour", "03", () => { close(); window.LackryptTour?.start(); }),
        menuButton("Take me somewhere", "04", placesMenu),
        menuButton("Quick answers", "05", answersMenu));
    }
    show();
  }

  function placesMenu() {
    panel(`<p>Where to?</p><div class="caesar-menu"></div><button type="button" class="caesar-back">← Back</button>`, false);
    const menu = bubble.querySelector(".caesar-menu");
    PLACES.forEach(([label, hash], i) => {
      const link = document.createElement("a");
      link.href = hash; link.innerHTML = `${label}<span>${String(i + 1).padStart(2, "0")}</span>`;
      link.addEventListener("click", () => close());
      menu.append(link);
    });
    bubble.querySelector(".caesar-back").addEventListener("click", openMenu);
  }

  function answersMenu() {
    panel(`<p>Ask me something.</p><div class="caesar-menu"></div><button type="button" class="caesar-back">← Back</button>`, false);
    const menu = bubble.querySelector(".caesar-menu");
    Object.keys(ANSWERS).forEach((question, i) => menu.append(menuButton(question, "?", () => {
      panel(`<p class="caesar-q">${question}</p><p>${ANSWERS[question]}</p><button type="button" class="caesar-back">← More questions</button>`);
      setExpression("happy");
      bubble.querySelector(".caesar-back").addEventListener("click", answersMenu);
    })));
    bubble.querySelector(".caesar-back").addEventListener("click", openMenu);
  }

  /* ------------------------------------------------------------ hide wizard (drives the real Studio) */
  const METHODS = [
    ["lsb", "LSB", "your picture", "image"], ["fourier", "Fourier", "your picture", "image"], ["text", "Zero-width text", "a sentence", "text"],
    ["diffusion", "Diffusion", "a new image · 23 bytes", "none"], ["diffusion-hd", "Diffusion HD", "a real-looking photo · 222 bytes", "none"],
    ["layered", "Layered", "a new image · 129 bytes", "none"],
  ];
  function hideStart() {
    wizard = true;
    setExpression("focused");
    panel(`<p class="caesar-q">Which algorithm should I use?</p><div class="caesar-chips"></div><button type="button" class="caesar-back">← Back</button>`);
    const chips = bubble.querySelector(".caesar-chips");
    for (const [value, label, note, carrier] of METHODS) {
      const b = document.createElement("button");
      b.type = "button"; b.className = "caesar-chip";
      b.innerHTML = `<b>${label}</b><small>${note}</small>`;
      b.addEventListener("click", () => hideCarrier({value, label, carrier}));
      chips.append(b);
    }
    bubble.querySelector(".caesar-back").addEventListener("click", openMenu);
  }
  function hideCarrier(job) {
    if (job.carrier === "none") return hideMessage(job);
    if (job.carrier === "text") {
      panel(`<p class="caesar-q">What ordinary sentence should carry it?</p>
        <textarea class="caesar-field" rows="3">Meet me at the library after class.</textarea>
        <div class="caesar-row"><button type="button" class="caesar-back">← Back</button><button type="button" class="button caesar-go">Next</button></div>`);
      bubble.querySelector(".caesar-go").addEventListener("click", () => hideMessage({...job, cover: bubble.querySelector("textarea").value}));
    } else {
      panel(`<p class="caesar-q">Feed me an image.</p>
        <label class="caesar-drop">Choose a PNG, JPEG, or WebP<input type="file" accept=".png,.jpg,.jpeg,.webp,image/png,image/jpeg,image/webp"></label>
        <div class="caesar-row"><button type="button" class="caesar-back">← Back</button><button type="button" class="button caesar-go">Use the sample image</button></div>`);
      bubble.querySelector("input").addEventListener("change", event => { const file = event.target.files[0]; if (file) hideMessage({...job, file}); });
      bubble.querySelector(".caesar-go").addEventListener("click", () => hideMessage({...job, sample: true}));
    }
    bubble.querySelector(".caesar-back").addEventListener("click", hideStart);
  }
  function hideMessage(job) {
    const limit = {diffusion: 23, "diffusion-hd": 222, layered: 129}[job.value];
    panel(`<p class="caesar-q">What's the secret?</p>
      <textarea class="caesar-field" rows="3" maxlength="${limit || 2000}" placeholder="meet at noon, gate 4"></textarea>
      ${limit ? `<small class="caesar-note">Up to ${limit} bytes for ${job.label}.</small>` : ""}
      <div class="caesar-row"><button type="button" class="caesar-back">← Back</button><button type="button" class="primary caesar-go" data-encrypt>Encrypt &amp; hide</button></div>`);
    bubble.querySelector(".caesar-back").addEventListener("click", () => hideCarrier(job));
    bubble.querySelector(".caesar-go").addEventListener("click", () => {
      const message = bubble.querySelector("textarea").value;
      if (!message.trim()) { bubble.querySelector("textarea").focus(); return; }
      hideRun({...job, message});
    });
  }
  function waitForEvent(names, timeout) {
    return new Promise(resolve => {
      const done = (event) => { names.forEach(n => document.removeEventListener(n, done)); clearTimeout(timer); resolve(event); };
      names.forEach(n => document.addEventListener(n, done));
      const timer = setTimeout(() => done({type: "timeout", detail: {message: "That took too long. Check the page for details."}}), timeout);
    });
  }
  async function hideRun(job) {
    locked = true;
    panel(`<p class="caesar-q">Encrypting with ${esc(job.label)}…</p><p class="caesar-note">I'm filling in the Studio for you. Watch it work.</p>`, true);
    setExpression("encrypt");
    location.hash = "#studio";
    await wait(500);
    const method = $("hide-method");
    method.value = job.value;
    method.dispatchEvent(new Event("change", {bubbles: true}));
    if (job.sample) $("sample").click();
    if (job.file) {
      const transfer = new DataTransfer(); transfer.items.add(job.file);
      $("carrier-file").files = transfer.files;
      $("carrier-file").dispatchEvent(new Event("change", {bubbles: true}));
    }
    if (job.sample || job.file) {
      for (let t = 0; t < 60 && $("carrier-preview").hidden; t++) await wait(100);
    }
    if (job.cover !== undefined) { $("cover-text").value = job.cover; $("cover-text").dispatchEvent(new Event("input", {bubbles: true})); }
    $("message").value = job.message;
    $("message").dispatchEvent(new Event("input", {bubbles: true}));
    const outcome = waitForEvent(["lackrypt:hidden", "lackrypt:failed"], job.value === "diffusion-hd" ? 900000 : 180000);
    $("hide-submit").click();
    const event = await outcome;
    if (event.type !== "lackrypt:hidden") return failure(event.detail.message, hideStart);
    const key = event.detail.key, masked = key.slice(0, 6) + "••••" + key.slice(-4);
    panel(`<p class="caesar-q">Done. Hidden with ${esc(job.label)}.</p>
      <p class="caesar-note">Your recovery key:</p><code class="caesar-key">${masked}</code>
      <div class="caesar-row"><button type="button" class="button" data-copy>Copy key</button><a class="button" data-download>Download</a></div>
      <div class="caesar-row"><button type="button" class="primary" data-chat>Send in chat</button></div>`);
    setExpression("happy");
    const download = bubble.querySelector("[data-download]");
    download.href = $("download").href; download.download = $("download").download;
    bubble.querySelector("[data-copy]").addEventListener("click", async event => {
      try { await navigator.clipboard.writeText(key); event.target.textContent = "Copied ✓"; } catch { bubble.querySelector(".caesar-key").textContent = key; }
    });
    bubble.querySelector("[data-chat]").addEventListener("click", () => { close(); $("send-chat").click(); });
    locked = false;
  }

  /* ------------------------------------------------------------ reveal wizard */
  function revealStart() {
    wizard = true;
    setExpression("focused");
    panel(`<p class="caesar-q">Feed me the image or text file.</p>
      <label class="caesar-drop">Choose the original PNG or TXT<input type="file" accept=".png,image/png,.txt,text/plain"></label>
      <button type="button" class="caesar-back">← Back</button>`);
    bubble.querySelector("input").addEventListener("change", event => { const file = event.target.files[0]; if (file) revealKey(file); });
    bubble.querySelector(".caesar-back").addEventListener("click", openMenu);
  }
  function revealKey(file) {
    panel(`<p class="caesar-q">Now paste the recovery key for <b>${esc(file.name)}</b>.</p>
      <input class="caesar-field" type="password" autocomplete="off" spellcheck="false" placeholder="Paste the key">
      <div class="caesar-row"><button type="button" class="caesar-back">← Back</button><button type="button" class="primary cyan caesar-go" data-encrypt data-xb-done="eye">Reveal</button></div>`);
    bubble.querySelector(".caesar-back").addEventListener("click", revealStart);
    const go = () => { const key = bubble.querySelector("input").value.trim(); if (key) revealRun(file, key); };
    bubble.querySelector(".caesar-go").addEventListener("click", go);
    bubble.querySelector("input").addEventListener("keydown", event => { if (event.key === "Enter") go(); });
  }
  async function revealRun(file, key) {
    locked = true;
    panel(`<p class="caesar-q">Trying every decoder…</p><p class="caesar-note">The key format and file tell me where to start.</p>`);
    setExpression("working");
    await window.LackryptRelay.receive(file);
    panel(`<p class="caesar-q">Trying every decoder…</p><p class="caesar-note">The key format and file tell me where to start.</p>`);
    setExpression("working");
    $("provided-key").value = key;
    $("provided-key").dispatchEvent(new Event("input", {bubbles: true}));
    const outcome = waitForEvent(["lackrypt:revealed", "lackrypt:failed"], key.startsWith("hd-") ? 600000 : 180000);
    $("recover-submit").click();
    const event = await outcome;
    if (event.type !== "lackrypt:revealed") return failure(event.detail.message, revealStart);
    panel(`<p class="caesar-q">The method was <b>${esc(event.detail.method)}</b>. I knew it.</p>
      <pre class="caesar-message">${esc(event.detail.message)}</pre>
      <div class="caesar-row"><button type="button" class="button caesar-back">Reveal another</button></div>`);
    setExpression("happy");
    bubble.querySelector(".caesar-back").addEventListener("click", revealStart);
    locked = false;
  }

  function failure(message, retry) {
    panel(`<p class="caesar-q">That didn't work.</p><p class="caesar-note">${esc(message)}</p>
      <div class="caesar-row"><button type="button" class="button caesar-back">Try again</button></div>`);
    setExpression(/key|authentic|found/i.test(message) ? "confused" : "error");
    bubble.querySelector(".caesar-back").addEventListener("click", retry);
    locked = false;
  }

  // When people reveal in the Studio themselves, Caesar names the method.
  document.addEventListener("lackrypt:revealed", event => {
    if (wizard) return;
    window.Caesar?.say(`Recovered. The method was <b>${esc(event.detail.method)}</b>. I knew it.`, "happy", {hold: 6000});
  });
  document.addEventListener("lackrypt:failed", event => {
    if (wizard || event.detail.operation !== "recover") return;
    setExpression("confused");
    setTimeout(() => { if (!locked) setExpression("idle"); }, 2200);
  });
  function show() {
    bubble.hidden = false;
    button.setAttribute("aria-expanded", "true");
  }
  function close() {
    wizard = false;
    mode = "closed";
    bubble.classList.remove("wide");
    bubble.hidden = true;
    button.setAttribute("aria-expanded", "false");
    locked = false;
    setExpression("idle");
  }
  // A click opens the menu, even over a passing remark; a second click closes it.
  button.addEventListener("click", () => (bubble.hidden || mode === "say" ? openMenu() : close()));
  document.addEventListener("keydown", event => { if (event.key === "Escape" && !bubble.hidden) { close(); button.focus(); } });
  // Close on outside clicks. composedPath still includes the panel when a clicked button was replaced.
  document.addEventListener("click", event => { if (!bubble.hidden && !locked && !event.composedPath().includes(dock)) close(); });

  // Other scripts can make Caesar speak or react: Caesar.say("…", "working")
  window.Caesar = {
    setExpression,
    say(html, mood = "happy", {hold = 0} = {}) {
      if (wizard) return;  // never interrupt a hide or reveal in progress
      const token = ++sayToken;
      mode = "say";
      bubble.classList.remove("wide");
      bubble.innerHTML = `<p>${html}</p>`;
      locked = true;
      setExpression(mood);
      show();
      if (hold) setTimeout(() => { if (token === sayToken && !wizard) close(); }, hold);
    },
    close,
    svg: robotSVG,
  };
})();
