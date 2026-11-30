/* The Learn course: seven short interactive lessons and a final quiz.
   Passing the quiz unlocks the rest of Lackrypt and starts Caesar's tour. */
(() => {
  "use strict";
  const root = document.getElementById("learn-root");
  if (!root) return;
  const create = (tag, text, cls) => { const n = document.createElement(tag); if (text !== undefined) n.textContent = text; if (cls) n.className = cls; return n; };
  const html = (tag, markup, cls) => { const n = create(tag, undefined, cls); n.innerHTML = markup; return n; };
  let progress = {lessons: [], course_passed: false};
  let save = async () => {};
  let current = 0;

  /* ------------------------------------------------------------ a small scene to hide things in */
  function drawScene(ctx, w, h) {
    const sky = ctx.createLinearGradient(0, 0, 0, h);
    sky.addColorStop(0, "#1b1440"); sky.addColorStop(1, "#5b3f8f");
    ctx.fillStyle = sky; ctx.fillRect(0, 0, w, h);
    let seed = 7; const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
    for (let i = 0; i < w * h / 90; i++) { ctx.fillStyle = `rgba(255,255,255,${0.3 + rnd() * 0.6})`; ctx.fillRect(rnd() * w, rnd() * h * 0.6, 1, 1); }
    ctx.fillStyle = "#f4f1c0"; ctx.beginPath(); ctx.arc(w * 0.78, h * 0.24, h * 0.11, 0, Math.PI * 2); ctx.fill();
    for (const [y, color, amp] of [[0.62, "#6e4fa3", 0.06], [0.72, "#4b3478", 0.05], [0.84, "#2c1f4d", 0.04]]) {
      ctx.fillStyle = color; ctx.beginPath(); ctx.moveTo(0, h);
      for (let x = 0; x <= w; x += 2) ctx.lineTo(x, h * y + Math.sin(x / w * 6 + y * 9) * h * amp);
      ctx.lineTo(w, h); ctx.fill();
    }
  }
  function sceneCanvas(w, h) { const c = document.createElement("canvas"); c.width = w; c.height = h; drawScene(c.getContext("2d"), w, h); return c; }
  const bits = text => [...new TextEncoder().encode(text)].flatMap(byte => [7, 6, 5, 4, 3, 2, 1, 0].map(i => (byte >> i) & 1));
  const bin8 = v => v.toString(2).padStart(8, "0");

  /* ------------------------------------------------------------ widgets */
  function caesarWidget() {
    const box = create("div", undefined, "widget");
    box.innerHTML = `
      <div class="widget-row"><label>Your message<input type="text" class="w-in" value="MEET AT NOON" maxlength="40"></label>
      <label>Shift: <b class="w-shift">3</b><input type="range" min="0" max="25" value="3" class="w-range"></label></div>
      <div class="compare">
        <figure><figcaption>Encryption (Caesar cipher)</figcaption><output class="w-out cipher"></output><p>Unreadable, but obviously a secret.</p></figure>
        <figure><figcaption>Steganography</figcaption><div class="w-scene"></div><p>Looks like an ordinary picture. Nobody knows to look.</p></figure>
      </div>`;
    const input = box.querySelector(".w-in"), range = box.querySelector(".w-range");
    box.querySelector(".w-scene").append(sceneCanvas(240, 140));
    const update = () => {
      const k = +range.value;
      box.querySelector(".w-shift").textContent = k;
      box.querySelector(".w-out").textContent = input.value.toUpperCase().replace(/[A-Z]/g, c => String.fromCharCode((c.charCodeAt(0) - 65 + k) % 26 + 65));
    };
    input.addEventListener("input", update); range.addEventListener("input", update); update();
    return box;
  }

  function birthdayWidget() {
    const box = create("section", undefined, "widget");
    box.setAttribute("aria-label", "Birthday attack lab");
    box.innerHTML = '<h3>Birthday attack lab</h3>' +
      '<p class="w-note">Generate simulated random nonces until one repeats. Reusing a nonce under the same AES-GCM key is dangerous.</p>' +
      '<div class="widget-row"><label>Simulated nonce size <select class="birthday-size">' +
      '<option value="12">12 bits</option><option value="16" selected>16 bits</option><option value="20">20 bits</option>' +
      '</select></label><button type="button" class="button birthday-start">Start attack</button></div>' +
      '<p class="w-note birthday-result" role="status" aria-live="polite">Choose a size and run the simulation.</p>' +
      '<canvas class="birthday-chart" width="640" height="240" role="img" aria-label="Estimated collision probability by number of draws"></canvas>' +
      '<p class="w-note">The curve approximates the chance of at least one collision. This simulation uses reduced-size nonces and a hypothetical shared key. Lackrypt uses a random 96-bit nonce and generates a fresh AES-256 key for each image or text export. The diffusion noise channel uses a separate design.</p>';
    const size = box.querySelector(".birthday-size");
    const result = box.querySelector(".birthday-result");
    const canvas = box.querySelector(".birthday-chart");
    canvas.style.maxWidth = "100%";
    canvas.style.height = "auto";

    function probability(draws, space) {
      return 1 - Math.exp(-draws * (draws - 1) / (2 * space));
    }

    function draw(bits, collisionAt) {
      const ctx = canvas.getContext("2d");
      const space = 2 ** bits;
      const fiftyPercent = Math.sqrt(2 * space * Math.log(2));
      const maxDraws = Math.ceil(Math.max(fiftyPercent * 2, (collisionAt || 0) * 1.1));
      const left = 55, top = 25, width = 545, height = 175;
      ctx.fillStyle = "#0b1421";
      ctx.fillRect(0, 0, canvas.width, canvas.height);
      ctx.font = "14px sans-serif";
      ctx.fillStyle = "#b2c5d5";
      ctx.strokeStyle = "#50677b";
      ctx.beginPath();
      ctx.moveTo(left, top);
      ctx.lineTo(left, top + height);
      ctx.lineTo(left + width, top + height);
      ctx.stroke();
      for (const fraction of [0, 0.5, 1]) {
        const y = top + height * (1 - fraction);
        ctx.fillText(Math.round(fraction * 100) + "%", 5, y + 5);
      }
      ctx.fillText("Draws", left + width - 35, 230);
      ctx.fillText("0", left, 220);
      ctx.fillText(maxDraws.toLocaleString(), left + width - 60, 220);
      ctx.strokeStyle = "#3fd8ff";
      ctx.lineWidth = 3;
      ctx.beginPath();
      for (let i = 0; i <= 200; i++) {
        const x = left + width * i / 200;
        const y = top + height * (1 - probability(maxDraws * i / 200, space));
        if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
      }
      ctx.stroke();
      if (collisionAt) {
        ctx.fillStyle = "#ff2bd6";
        ctx.beginPath();
        ctx.arc(left + width * collisionAt / maxDraws,
          top + height * (1 - probability(collisionAt, space)), 6, 0, Math.PI * 2);
        ctx.fill();
      }
    }

    let celebration;
    function celebrate() {
      celebration?.remove();
      if (document.body.classList.contains("motion-paused") ||
          window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;

      celebration = create("div");
      celebration.setAttribute("aria-hidden", "true");
      Object.assign(celebration.style, {
        position: "absolute", inset: "0", overflow: "hidden",
        pointerEvents: "none", zIndex: "2"
      });
      box.style.position = "relative";
      box.append(celebration);
      const burst = celebration;
      const colors = ["#3fd8ff", "#ff2bd6", "#fff2a8", "#ffffff"];
      for (let i = 0; i < 28; i++) {
        const piece = create("span");
        Object.assign(piece.style, {
          position: "absolute", left: (15 + Math.random() * 70) + "%",
          top: "22%", width: "7px", height: "11px",
          background: colors[i % colors.length], borderRadius: "2px"
        });
        celebration.append(piece);
        const animation = piece.animate([
          { transform: "translate(0, 0) rotate(0deg)", opacity: 1 },
          { transform: "translate(" + ((Math.random() - 0.5) * 240) + "px, " +
              (150 + Math.random() * 160) + "px) rotate(" +
              (360 + Math.random() * 540) + "deg)", opacity: 0 }
        ], { duration: 900 + Math.random() * 600, easing: "ease-out", fill: "forwards" });
        if (i === 27) animation.onfinish = () => burst.remove();
      }
    }

    size.addEventListener("change", () => {
      result.textContent = "Choose a size and run the simulation.";
      draw(Number(size.value));
    });
    box.querySelector(".birthday-start").addEventListener("click", () => {
      const bits = Number(size.value);
      const seen = new Map();
      const values = new Uint32Array(1);
      let draws = 0;
      let nonce;
      do {
        crypto.getRandomValues(values);
        nonce = values[0] % (2 ** bits);
        draws++;
        if (seen.has(nonce)) break;
        seen.set(nonce, draws);
      } while (true);
      const hex = nonce.toString(16).padStart(Math.ceil(bits / 4), "0");
      const chance = probability(draws, 2 ** bits) * 100;
      result.textContent = "Collision at draw " + draws.toLocaleString() + ": nonce 0x" + hex +
        " first appeared at draw " + seen.get(nonce).toLocaleString() +
        ". Approximate chance by this point: " + chance.toFixed(1) + "%.";
      draw(bits, draws);
      celebrate();
    });
    draw(Number(size.value));
    return box;
  }


  function pixelWidget() {
    const box = create("div", undefined, "widget");
    box.innerHTML = `
      <div class="pixel-grid">
        ${["R", "G", "B"].map((c, i) => `<label class="chan chan-${c}">${c}<input type="range" min="0" max="255" value="${[120, 64, 200][i]}" data-c="${i}"><code></code></label>`).join("")}
      </div>
      <div class="swatches"><figure><div class="sw a"></div><figcaption>Original</figcaption></figure>
      <figure><div class="sw b"></div><figcaption>Last bits flipped</figcaption></figure></div>
      <p class="w-note">The last bit changes each value by 1 out of 255. Your eye can't tell the two colours apart.</p>`;
    const inputs = [...box.querySelectorAll("input")];
    const update = () => {
      const v = inputs.map(i => +i.value);
      inputs.forEach((input, i) => { const b = bin8(v[i]); input.nextElementSibling.innerHTML = `${b.slice(0, 7)}<mark>${b[7]}</mark> = ${v[i]}`; });
      box.querySelector(".sw.a").style.background = `rgb(${v})`;
      box.querySelector(".sw.b").style.background = `rgb(${v.map(x => x ^ 1)})`;
    };
    inputs.forEach(i => i.addEventListener("input", update)); update();
    return box;
  }

  function lsbWidget() {
    const box = create("div", undefined, "widget");
    box.innerHTML = `
      <div class="widget-row"><label>Secret word<input type="text" class="w-in" value="hi there" maxlength="12"></label></div>
      <p class="w-bits"></p>
      <div class="compare three">
        <figure><figcaption>Cover</figcaption><canvas class="c-cover"></canvas></figure>
        <figure><figcaption>Stego (looks the same)</figcaption><canvas class="c-stego"></canvas></figure>
        <figure><figcaption>Lowest-bit layer, changed pixels in pink</figcaption><canvas class="c-plane"></canvas></figure>
      </div>`;
    const W = 32, H = 20;
    const cover = sceneCanvas(W, H).getContext("2d").getImageData(0, 0, W, H);
    const draw = (cls, data) => { const c = box.querySelector(cls); c.width = W; c.height = H; c.getContext("2d").putImageData(data, 0, 0); };
    const update = () => {
      const b = bits(box.querySelector(".w-in").value);
      box.querySelector(".w-bits").innerHTML = `<span>${b.length} bits:</span> ` + b.map((x, i) => `<i class="${i % 8 === 0 ? "byte" : ""}">${x}</i>`).join("");
      const stego = new ImageData(new Uint8ClampedArray(cover.data), W, H), plane = new ImageData(W, H);
      for (let p = 0; p < W * H; p++) {
        const o = p * 4;
        if (p < b.length) stego.data[o] = (stego.data[o] & 254) | b[p];
        const changed = stego.data[o] !== cover.data[o];
        const lsb = stego.data[o] & 1;
        plane.data.set(changed ? [255, 58, 210, 255] : lsb ? [200, 230, 255, 255] : [10, 20, 34, 255], o);
      }
      draw(".c-cover", cover); draw(".c-stego", stego); draw(".c-plane", plane);
    };
    box.querySelector(".w-in").addEventListener("input", update); update();
    return box;
  }

  function zeroWidthWidget() {
    const box = create("div", undefined, "widget");
    box.innerHTML = `
      <div class="widget-row"><label>Cover sentence<input type="text" class="w-cover" value="Meet me at the library after class." maxlength="80"></label>
      <label>Secret<input type="text" class="w-secret" value="hi" maxlength="6"></label></div>
      <label class="toggle"><input type="checkbox" class="w-xray"> X-ray: show the invisible characters</label>
      <output class="w-text"></output>
      <p class="w-note w-count"></p>`;
    const update = () => {
      const cover = box.querySelector(".w-cover").value, secret = box.querySelector(".w-secret").value;
      const hidden = bits(secret).map(b => b ? "‌" : "​").join("");
      const cut = cover.indexOf(" ") > 0 ? cover.indexOf(" ") : cover.length;
      const xray = box.querySelector(".w-xray").checked;
      const out = box.querySelector(".w-text");
      out.replaceChildren(document.createTextNode(cover.slice(0, cut)));
      if (xray) for (const ch of hidden) out.append(create("mark", ch === "‌" ? "1" : "0"));
      else out.append(document.createTextNode(hidden));
      out.append(document.createTextNode(cover.slice(cut)));
      box.querySelector(".w-count").textContent = `You see ${cover.length} characters. The text really has ${cover.length + hidden.length}.`;
    };
    box.querySelectorAll("input").forEach(i => i.addEventListener("input", update)); update();
    return box;
  }

  function fourierWidget() {
    const box = create("div", undefined, "widget");
    box.innerHTML = `
      <div class="fourier-layout">
        <figure><figcaption>Pick a frequency (u, v)</figcaption><div class="freq-grid"></div></figure>
        <figure><figcaption>Its pattern</figcaption><canvas class="c-basis" width="8" height="8"></canvas></figure>
        <figure><figcaption>8×8 block after a nudge</figcaption><canvas class="c-block" width="8" height="8"></canvas></figure>
      </div>
      <label>Nudge strength <b class="w-s">6</b><input type="range" min="0" max="40" value="6" class="w-range"></label>
      <p class="w-note">Lackrypt nudges frequency (2, 1) in each 8×8 block of the blue channel onto an "even" or "odd" step to store one bit. A small nudge spreads over the whole block, so no single pixel stands out.</p>`;
    let u = 2, v = 1;
    const grid = box.querySelector(".freq-grid");
    for (let y = 0; y < 8; y++) for (let x = 0; x < 8; x++) {
      const cell = create("button", "", "freq"); cell.type = "button"; cell.title = `(${x}, ${y})`;
      cell.addEventListener("click", () => { u = x; v = y; update(); });
      grid.append(cell);
    }
    const basis = (x, y) => Math.cos((2 * x + 1) * u * Math.PI / 16) * Math.cos((2 * y + 1) * v * Math.PI / 16);
    const update = () => {
      const s = +box.querySelector(".w-range").value;
      box.querySelector(".w-s").textContent = s;
      [...grid.children].forEach((c, i) => c.classList.toggle("on", i === v * 8 + u));
      for (const [cls, f] of [[".c-basis", (x, y) => 128 + 120 * basis(x, y)], [".c-block", (x, y) => 128 + s * basis(x, y)]]) {
        const ctx = box.querySelector(cls).getContext("2d"), img = ctx.createImageData(8, 8);
        for (let y = 0; y < 8; y++) for (let x = 0; x < 8; x++) { const g = Math.max(0, Math.min(255, f(x, y))); img.data.set([g * .4, g * .85, g, 255], (y * 8 + x) * 4); }
        ctx.putImageData(img, 0, 0);
      }
    };
    box.querySelector(".w-range").addEventListener("input", update); update();
    return box;
  }

  function diffusionWidget() {
    const box = create("div", undefined, "widget");
    box.innerHTML = `
      <div class="compare two">
        <figure><figcaption>From noise to picture</figcaption><canvas class="c-diff"></canvas></figure>
        <figure class="steps-copy"><figcaption>Denoising step <b class="w-step">0</b> / 50</figcaption>
          <input type="range" min="0" max="50" value="0" class="w-range">
          <label class="toggle"><input type="checkbox" class="w-signs" checked> Show the message in the noise's signs</label>
          <p class="w-note">Every pixel of the starting noise is a random number. Lackrypt picks whether each one is <b class="pos">+</b> or <b class="neg">−</b> from your encrypted message, so the noise still looks perfectly random. The model turns it into a picture. With the key, Lackrypt runs the model backwards to read the signs again.</p></figure>
      </div>`;
    const N = 32;
    const target = sceneCanvas(N, N).getContext("2d").getImageData(0, 0, N, N).data;
    let seed = 3; const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
    const msg = bits("hi");
    const noise = Array.from({length: N * N * 3}, (_, i) => {
      const mag = Math.abs(Math.sqrt(-2 * Math.log(rnd() + 1e-9)) * Math.cos(2 * Math.PI * rnd()));
      const sign = i < msg.length * 3 ? (msg[Math.floor(i / 3)] ? 1 : -1) : (rnd() < .5 ? -1 : 1);
      return sign * mag;
    });
    const canvas = box.querySelector(".c-diff"); canvas.width = N; canvas.height = N;
    const ctx = canvas.getContext("2d");
    const update = () => {
      const step = +box.querySelector(".w-range").value, t = step / 50;
      box.querySelector(".w-step").textContent = step;
      const img = ctx.createImageData(N, N), showSigns = box.querySelector(".w-signs").checked && step === 0;
      for (let p = 0; p < N * N; p++) for (let c = 0; c < 3; c++) {
        const n = 128 + noise[p * 3 + c] * 60;
        img.data[p * 4 + c] = n * (1 - t) + target[p * 4 + c] * t;
      }
      for (let p = 0; p < N * N; p++) img.data[p * 4 + 3] = 255;
      if (showSigns) for (let p = 0; p < msg.length; p++) img.data.set(noise[p * 3] > 0 ? [255, 58, 210, 255] : [63, 216, 255, 255], p * 4);
      ctx.putImageData(img, 0, 0);
    };
    box.querySelectorAll("input").forEach(i => i.addEventListener("input", update)); update();
    return box;
  }

  function detectWidget() {
    const box = create("div", undefined, "widget");
    box.innerHTML = `
      <label>Share of pixels carrying hidden bits: <b class="w-rate">0%</b><input type="range" min="0" max="100" value="0" class="w-range"></label>
      <div class="histogram" aria-label="Histogram of red values 96 to 159"></div>
      <p class="w-note">Each bar pair is a value and its neighbour, like 120 and 121. Natural photos have uneven pairs. Overwriting last bits with random message bits makes each pair even out, and that's a statistical fingerprint analysts look for. Lackrypt's Analyze page measures it.</p>`;
    // A photo-like spread of red values: a smooth curve where neighbouring values differ.
    let s0 = 5; const r0 = () => (s0 = (s0 * 16807) % 2147483647) / 2147483647;
    const base = [];
    for (let v = 96; v < 160; v++) {
      const n = Math.round(260 * Math.exp(-((v - 128) ** 2) / 260) * (0.45 + r0() * 1.1) + 20);
      for (let i = 0; i < n; i++) base.push(v);
    }
    const update = () => {
      const rate = +box.querySelector(".w-range").value / 100;
      box.querySelector(".w-rate").textContent = Math.round(rate * 100) + "%";
      let seed = 11; const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
      const counts = new Array(256).fill(0);
      for (let value of base) { if (rnd() < rate) value = (value & 254) | (rnd() < .5 ? 1 : 0); counts[value]++; }
      const lo = 96, hi = 160, max = Math.max(...counts.slice(lo, hi), 1);
      const hist = box.querySelector(".histogram"); hist.replaceChildren();
      for (let v = lo; v < hi; v++) { const bar = create("i", "", v % 2 ? "odd" : "even"); bar.style.height = (counts[v] / max * 100) + "%"; bar.title = `${v}: ${counts[v]}`; hist.append(bar); }
    };
    box.querySelector(".w-range").addEventListener("input", update); update();
    return box;
  }

  /* ------------------------------------------------------------ lessons */
  const LESSONS = [
    {id: "intro", level: "Basics", title: "Hide it, or lock it?", widget: caesarWidget,
      text: ["<b>Encryption</b> scrambles a message so only someone with the key can read it. Everyone can still see that a secret exists.",
        "<b>Steganography</b> hides the message inside something ordinary, like a photo or a sentence, so nobody knows a secret is there.",
        "Lackrypt does both: it encrypts your message first, then hides it."],
      idea: "Encryption hides what a message says. Steganography hides that it exists."},
    {id: "pixels", level: "Basics", title: "Pixels are just numbers", widget: pixelWidget,
      text: ["Every pixel is three numbers from 0 to 255: red, green, and blue. Each number is stored as 8 bits.",
        "The last bit, the <b>least significant bit (LSB)</b>, changes the value by only 1. Flip it and the colour barely moves."],
      idea: "Tiny changes to the last bit are invisible to the eye."},
    {id: "lsb", level: "Core", title: "Hiding in the last bit", widget: lsbWidget, try: ["#studio", "Try LSB in the Studio"],
      text: ["To hide a message, Lackrypt turns it into bits and writes each bit into the last bit of a pixel value.",
        "The picture looks identical. Only the lowest-bit layer changes."],
      idea: "LSB hiding stores one message bit per colour value. Resizing or compressing the image destroys it, so always send the original PNG."},
    {id: "text", level: "Core", title: "Invisible text", widget: zeroWidthWidget, try: ["#studio", "Hide text in the Studio"],
      text: ["Text can carry secrets too. Unicode has <b>zero-width characters</b> that take up no space on screen.",
        "Lackrypt writes your encrypted bits as a run of two different zero-width characters, a 0 and a 1, between ordinary words."],
      idea: "Zero-width characters are invisible, but they are still there. Copying through some apps can strip them."},
    {id: "fourier", level: "Advanced", title: "Hiding in frequencies", widget: fourierWidget,
      text: ["Instead of changing individual pixels, you can change the <b>frequencies</b> of an image: how fast brightness ripples across a small block.",
        "Fourier hiding splits the image into 8×8 blocks and stores one bit in a chosen frequency of each block."],
      idea: "Frequency hiding spreads each bit across a whole block, which survives small rounding better than raw LSBs."},
    {id: "diffusion", level: "Advanced", title: "Messages as noise", widget: diffusionWidget, try: ["#studio", "Generate a diffusion image"],
      text: ["A diffusion model is an AI that turns random noise into a picture, step by step.",
        "Lackrypt chooses that noise from your encrypted message, so the message becomes a brand-new image instead of being added to one. Layered mode adds Fourier on top for longer messages."],
      idea: "There is no original image to compare with, which makes diffusion hiding very hard to detect without the key."},
    {id: "detect", level: "Advanced", title: "Catching hidden data", widget: detectWidget, try: ["#analyze", "Open the analyzers"],
      text: ["<b>Steganalysis</b> is the art of finding hidden data. With the key, the answer is certain: the message either decrypts or it doesn't.",
        "Without the key, analysts look for fingerprints: known file structures, and statistics that natural images don't have."],
      idea: "Good hiding leaves statistics untouched. Each method leaves different traces, so Lackrypt runs several checks."},
  ];

  const QUIZ = [
    ["What does steganography hide that encryption does not?", ["The fact that a message exists", "The length of the key", "The sender's name", "Nothing, they are the same"], 0,
      "Encryption hides the content but shows a secret exists. Steganography hides its existence."],
    ["Changing a pixel value from 120 to 121 changes which bit?", ["The first bit", "The least significant bit", "Every bit", "None"], 1,
      "120 is 01111000 and 121 is 01111001. Only the last, least significant bit changes."],
    ["Why must you send the stego PNG without resizing or recompressing it?", ["It makes the file smaller", "Editing destroys the hidden bits", "PNGs can't be resized", "The key changes"], 1,
      "Hidden bits live in exact pixel values. Resizing or lossy compression changes them and the message is lost."],
    ["Zero-width text hiding works by…", ["Using a tiny font", "Inserting invisible Unicode characters", "Changing letter colours", "Adding extra spaces"], 1,
      "Two different zero-width characters stand for 0 and 1 and take up no visible space."],
    ["Fourier hiding stores bits in…", ["The file name", "Frequency coefficients of 8×8 blocks", "The image's metadata", "The alpha channel"], 1,
      "Each 8×8 block of the blue channel carries a bit in one frequency coefficient."],
    ["In Lackrypt's diffusion mode, where does the message live?", ["In the image's corners", "In the signs of the starting noise", "In the PNG metadata", "In a hidden layer"], 1,
      "The encrypted bits choose + or − for the noise the model starts from."],
    ["What do you need to read a hidden message in Lackrypt?", ["Only the image", "The image and its recovery key", "The sender's password", "An admin account"], 1,
      "The image carries encrypted bits. The recovery key, sent separately, decrypts and authenticates them."],
    ["Why can LSB hiding be detected without the key?", ["It makes images blurry", "It evens out pairs of neighbouring values", "It always adds a watermark", "It can't be detected"], 1,
      "Random message bits make counts of values like 120 and 121 even out, which natural images rarely do."],
  ];
  const PASS = 6;

  /* ------------------------------------------------------------ layout */
  root.className = "course";
  root.innerHTML = "";
  const nav = create("aside", undefined, "course-nav hud");
  const stage = create("section", undefined, "course-stage hud");
  stage.setAttribute("aria-live", "polite");
  root.append(nav, stage);

  function done(id) { return progress.lessons?.includes(id); }
  function renderNav() {
    const completed = LESSONS.filter(l => done(l.id)).length;
    nav.innerHTML = `<p class="eyebrow">Course progress</p><div class="course-bar"><i style="width:${(completed + (progress.course_passed ? 1 : 0)) / (LESSONS.length + 1) * 100}%"></i></div>
      <p class="course-count">${completed} / ${LESSONS.length} lessons${progress.course_passed ? " · quiz passed" : ""}</p>`;
    const list = create("ol", undefined, "course-list");
    LESSONS.forEach((lesson, i) => {
      const item = create("li");
      const button = create("button", undefined, "course-item" + (i === current ? " on" : "") + (done(lesson.id) ? " done" : ""));
      button.type = "button";
      button.innerHTML = `<span class="n">${done(lesson.id) ? "✓" : String(i + 1).padStart(2, "0")}</span><span><b>${lesson.title}</b><small>${lesson.level}</small></span>`;
      button.addEventListener("click", () => show(i));
      item.append(button); list.append(item);
    });
    const quizItem = create("li");
    const quizButton = create("button", undefined, "course-item quiz" + (current === LESSONS.length ? " on" : "") + (progress.course_passed ? " done" : ""));
    quizButton.type = "button";
    quizButton.innerHTML = `<span class="n">${progress.course_passed ? "✓" : "?"}</span><span><b>Final quiz</b><small>${QUIZ.length} questions · pass with ${PASS}</small></span>`;
    quizButton.addEventListener("click", () => show(LESSONS.length));
    quizItem.append(quizButton); list.append(quizItem);
    nav.append(list);
    window.LackryptHUD?.frame(root);
  }

  function animate() { stage.classList.remove("lesson-enter"); void stage.offsetWidth; stage.classList.add("lesson-enter"); }

  function show(index) {
    current = Math.max(0, Math.min(LESSONS.length, index));
    renderNav();
    if (current === LESSONS.length) return renderQuiz();
    const lesson = LESSONS[current];
    stage.replaceChildren();
    stage.append(html("div", `<span class="chip">${lesson.level}</span><span class="lesson-n">Lesson ${current + 1} of ${LESSONS.length}</span>`, "lesson-meta"),
      create("h2", lesson.title, "lesson-title"));
    for (const paragraph of lesson.text) stage.append(html("p", paragraph, "lesson-text"));
    stage.append(lesson.widget());
    if (lesson.id === "intro") stage.append(birthdayWidget());
    stage.append(html("div", `<b>Key idea</b><p>${lesson.idea}</p>`, "key-idea"));
    const actions = create("div", undefined, "actions lesson-actions");
    const back = create("button", "← Back", "button"); back.type = "button"; back.disabled = current === 0;
    back.addEventListener("click", () => show(current - 1));
    const next = create("button", current === LESSONS.length - 1 ? "Complete and take the quiz" : "Complete lesson", "primary");
    next.type = "button"; next.dataset.encrypt = ""; next.dataset.xbDone = "unlock";
    next.addEventListener("click", async () => {
      if (!done(lesson.id)) progress = await save({lessons: [lesson.id]}) || {...progress, lessons: [...(progress.lessons || []), lesson.id]};
      show(current + 1);
    });
    actions.append(back, next);
    if (lesson.try && progress.course_passed) {
      const tryIt = create("a", lesson.try[1] + " →", "button"); tryIt.href = lesson.try[0]; actions.append(tryIt);
    }
    stage.append(actions);
    window.LackryptHUD?.upgradeAll(stage);
    animate();
    window.scrollTo({top: 0, behavior: "smooth"});
  }

  function renderQuiz() {
    let q = 0, score = 0;
    const ask = () => {
      stage.replaceChildren();
      if (q === QUIZ.length) return result();
      const [question, options, answer, why] = QUIZ[q];
      const choices = options.map((text, i) => ({ text, correct: i === answer }));
      for (let i = choices.length - 1; i > 0; i--) {
        const j = Math.floor(Math.random() * (i + 1));
        [choices[i], choices[j]] = [choices[j], choices[i]];
      }
      stage.append(html("div", `<span class="chip pink">Final quiz</span><span class="lesson-n">Question ${q + 1} of ${QUIZ.length} · score ${score}</span>`, "lesson-meta"),
        create("h2", question, "lesson-title"));
      const list = create("div", undefined, "quiz-options");
      choices.forEach(({ text, correct }, i) => {
        const button = create("button", undefined, "quiz-option");
        button.type = "button";
        button.innerHTML = `<span class="letter">${"ABCD"[i]}</span><span>${text}</span>`;
        button.addEventListener("click", () => {
          if (list.dataset.answered) return;
          list.dataset.answered = "1";
          const right = correct;
          if (right) score++;
          [...list.children].forEach((b, j) => { b.disabled = true; b.classList.add(choices[j].correct ? "right" : j === i ? "wrong" : "dim"); });
          const feedback = html("div", `<b>${right ? "Correct." : "Not quite."}</b> ${why}`, "quiz-feedback " + (right ? "right" : "wrong"));
          const next = create("button", q === QUIZ.length - 1 ? "See my result" : "Next question →", "primary"); next.type = "button";
          next.addEventListener("click", () => { q++; ask(); });
          stage.append(feedback, next);
          window.Caesar?.setExpression(right ? "happy" : "confused");
          setTimeout(() => window.Caesar?.setExpression("idle"), 1600);
          next.focus();
        });
        list.append(button);
      });
      stage.append(list);
      animate();
    };
    const result = async () => {
      const passed = score >= PASS, percent = Math.round(score / QUIZ.length * 100);
      stage.append(html("div", `<span class="chip ${passed ? "" : "pink"}">${passed ? "Passed" : "Try again"}</span>`, "lesson-meta"),
        create("h2", passed ? "You're cleared for the lab." : "Almost there.", "lesson-title"),
        html("p", `You scored <b>${score} / ${QUIZ.length}</b> (${percent}%). ${passed ? "The Studio, Chats, Gallery, and Analyze are now unlocked." : `You need ${PASS} to pass. Review the lessons and try again.`}`, "lesson-text"));
      const actions = create("div", undefined, "actions");
      if (passed) {
        const wasPassed = progress.course_passed;
        progress = await save({course_passed: true, quiz_score: percent}) || {...progress, course_passed: true};
        renderNav();
        document.dispatchEvent(new CustomEvent("lackrypt:course-passed", {detail: {first: !wasPassed}}));
        const tour = create("button", "Start Caesar's tour", "primary"); tour.type = "button"; tour.dataset.encrypt = "";
        tour.addEventListener("click", () => window.LackryptTour?.start());
        const studio = create("a", "Go to the Studio →", "button"); studio.href = "#studio";
        actions.append(tour, studio);
        window.Caesar?.say("<b>Veni, vidi, encrypti.</b> You passed! Want me to show you around?", "happy", {hold: 8000});
      } else {
        save({quiz_score: percent});
        const retry = create("button", "Retake the quiz", "primary"); retry.type = "button";
        retry.addEventListener("click", renderQuiz);
        const review = create("button", "Review lesson 1", "button"); review.type = "button";
        review.addEventListener("click", () => show(0));
        actions.append(retry, review);
      }
      stage.append(actions);
      window.LackryptHUD?.upgradeAll(stage);
      animate();
    };
    ask();
  }

  window.LackryptCourse = {
    init(initial, saver) {
      progress = {lessons: [], ...initial};
      save = saver;
      const firstOpen = LESSONS.findIndex(l => !done(l.id));
      show(progress.course_passed ? 0 : firstOpen === -1 ? LESSONS.length : firstOpen);
      document.body.classList.toggle("course-locked", !progress.course_passed);
    },
    passed: () => Boolean(progress.course_passed),
    async save(update) { const next = await save(update); if (next) progress = next; return next; },
  };
  document.addEventListener("lackrypt:course-passed", () => document.body.classList.remove("course-locked"));
})();

