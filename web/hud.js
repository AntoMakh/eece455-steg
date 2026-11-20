/* Shared HUD behaviour: neon frames, the EncryptButton, and page transitions. */
(() => {
  "use strict";
  const SVG_NS = "http://www.w3.org/2000/svg";
  const reducedMotion = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches ||
    document.body.classList.contains("motion-paused");

  /* ------------------------------------------------------------ frames
     The reference box: a cyan chamfered outline with a notch, pink lines offset
     around two corners, and a short thick accent bar. Redrawn when the panel resizes. */
  function framePath(w, h, c, notchAt) {
    const n = Math.min(Math.max(notchAt * w, 60), w - 90);
    return `M${c} 0 H${n} L${n + 12} 12 H${w - c} L${w} ${c} V${h - c} L${w - c} ${h} H${c} L0 ${h - c} V${c} Z`;
  }
  function drawFrame(panel) {
    const w = panel.offsetWidth, h = panel.offsetHeight;
    if (!w || !h) return;
    let svg = panel.querySelector(":scope > svg.hud-frame");
    if (!svg) {
      svg = document.createElementNS(SVG_NS, "svg");
      svg.classList.add("hud-frame");
      svg.setAttribute("aria-hidden", "true");
      svg.setAttribute("fill", "none");
      panel.prepend(svg);
    }
    const c = Math.min(18, w / 8, h / 8), o = 7;
    const accent = panel.dataset.hud !== "plain";
    svg.setAttribute("viewBox", `0 0 ${w} ${h}`);
    svg.innerHTML = `
      <path class="fill" d="${framePath(w, h, c, .4)}"/>
      <path class="c" stroke-width="2" stroke-linejoin="round" d="${framePath(w, h, c, .4)}"/>
      ${accent ? `
      <path class="p" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" d="M${-o} ${Math.min(h * .32, 180)} V${c - 2} L${c - 2} ${-o} H${Math.min(w * .24, 220)}"/>
      <path class="p" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" d="M${w + o} ${h - Math.min(h * .32, 180)} V${h - c + 2} L${w - c + 2} ${h + o} H${w - Math.min(w * .24, 220)}"/>
      <path class="c" stroke-width="6" stroke-linecap="round" d="M${w - 92} ${-o - 1} H${w - 32}"/>` : ""}`;
  }
  const frameObserver = new ResizeObserver(entries => entries.forEach(entry => drawFrame(entry.target)));
  function frame(root = document) {
    root.querySelectorAll(".hud").forEach(panel => {
      if (panel.dataset.hudReady) return;
      panel.dataset.hudReady = "1";
      frameObserver.observe(panel);
      drawFrame(panel);
    });
  }

  /* ------------------------------------------------------------ EncryptButton
     A plain-JS version of the shared React EncryptButton: HUD corner brackets,
     a backlight, a sweeping scan beam, lock / terminal / unlock icons, and a label
     that scrambles and resolves on hover or keyboard focus. */
  const ICONS = {
    lock: '<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
    unlock: '<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 7.8-1"/>',
    terminal: '<path d="M4 17l6-6-6-6M12 19h8"/>',
    eye: '<path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
  };
  const SCRAMBLE = "010101_!@#$%^&*()<>{}[]░▒▓█";
  const CYCLES_PER_CHAR = 4, SHUFFLE_MS = 30;

  function setIcon(button, name) {
    const slot = button.querySelector(".xb-icon");
    if (slot && slot.dataset.icon !== name) {
      slot.dataset.icon = name;
      slot.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true">${ICONS[name]}</svg>`;
    }
  }

  function buildEncryptButton(button, label) {
    button.dataset.xbLabel = label;
    button.setAttribute("aria-label", label);
    const idle = button.dataset.xbIdle || "lock";
    button.innerHTML = `
      <span class="xb-corner tl" aria-hidden="true"></span><span class="xb-corner tr" aria-hidden="true"></span>
      <span class="xb-corner bl" aria-hidden="true"></span><span class="xb-corner br" aria-hidden="true"></span>
      <span class="xb-glow" aria-hidden="true"></span><span class="xb-beam" aria-hidden="true"></span>
      <span class="xb-icon" aria-hidden="true"></span>
      <span class="xb-text" aria-hidden="true"><span class="xb-ghost"></span><span class="xb-live"></span></span>`;
    button.querySelector(".xb-ghost").textContent = label;
    button.querySelector(".xb-live").textContent = label;
    setIcon(button, idle);
  }

  function upgradeEncryptButton(button) {
    if (button.dataset.xbReady) return;
    button.dataset.xbReady = "1";
    button.classList.add("xbtn");
    let timer = null;
    const observer = new MutationObserver(() => {
      // Existing page code sets textContent; rebuild with the new label.
      if (!button.querySelector(".xb-live")) {
        observer.disconnect();
        buildEncryptButton(button, button.textContent.trim());
        observer.observe(button, {childList: true});
      }
    });
    buildEncryptButton(button, button.textContent.trim());
    observer.observe(button, {childList: true});

    const live = () => button.querySelector(".xb-live");
    const stop = () => {
      clearInterval(timer);
      timer = null;
      button.classList.remove("is-hover", "is-done");
      if (live()) live().textContent = button.dataset.xbLabel;
      setIcon(button, button.dataset.xbIdle || "lock");
    };
    const start = () => {
      stop();
      button.classList.add("is-hover");
      if (reducedMotion()) { button.classList.add("is-done"); setIcon(button, button.dataset.xbDone || "unlock"); return; }
      setIcon(button, "terminal");
      const text = button.dataset.xbLabel;
      let step = 0;
      const total = text.length * CYCLES_PER_CHAR;
      timer = setInterval(() => {
        if (!live()) return stop();
        live().textContent = [...text].map((char, index) =>
          step / CYCLES_PER_CHAR > index || char === " " ? char : SCRAMBLE[Math.floor(Math.random() * SCRAMBLE.length)]
        ).join("");
        if (++step > total) {
          clearInterval(timer);
          timer = null;
          live().textContent = text;
          button.classList.add("is-done");
          setIcon(button, button.dataset.xbDone || "unlock");
        }
      }, SHUFFLE_MS);
    };
    button.addEventListener("mouseenter", start);
    button.addEventListener("focus", () => { if (button.matches(":focus-visible")) start(); });
    button.addEventListener("mouseleave", stop);
    button.addEventListener("blur", stop);
  }
  function upgradeAll(root = document) { root.querySelectorAll("[data-encrypt]").forEach(upgradeEncryptButton); }

  /* ------------------------------------------------------------ page transitions */
  function enter(panel) {
    if (!panel) return;
    panel.classList.remove("page-enter");
    void panel.offsetWidth;  // restart the animation
    panel.classList.add("page-enter");
    requestAnimationFrame(() => frame(panel));
  }

  window.LackryptHUD = { frame, drawFrame, upgradeEncryptButton, upgradeAll, enter, reducedMotion };
  const ready = () => { frame(); upgradeAll(); };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", ready);
  else ready();
})();
