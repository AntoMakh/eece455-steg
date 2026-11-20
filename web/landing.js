/* Landing page: decrypting headline, the 3D ASCII lock, scroll reveals, smooth exits. */
(() => {
  "use strict";
  const reduced = () => window.LackryptHUD?.reducedMotion?.() ?? false;
  const GLYPHS = "01<>[]{}#$%&*+=?/\\░▒▓";

  // Headline lines resolve from noise, left to right.
  function decrypt(node, delay = 0) {
    const text = node.textContent;
    if (reduced()) return;
    node.style.minWidth = node.offsetWidth + "px";
    let frame = 0;
    const total = text.length * 3 + 10;
    setTimeout(() => {
      const timer = setInterval(() => {
        node.textContent = [...text].map((char, index) =>
          char === " " || frame / 3 > index ? char : GLYPHS[(Math.random() * GLYPHS.length) | 0]).join("");
        if (++frame > total) { clearInterval(timer); node.textContent = text; }
      }, 28);
    }, delay);
  }
  document.querySelectorAll("[data-scramble]").forEach((node, i) => decrypt(node, 250 + i * 320));

  // 3D ASCII padlock; hovering any call to action unlocks it.
  const canvas = document.getElementById("ascii-lock");
  if (canvas && window.LackryptASCII) {
    const lock = window.LackryptASCII.create(canvas, {cols: 92, rows: 44, fontSize: 13});
    document.querySelectorAll("[data-unlock]").forEach(el => {
      el.addEventListener("mouseenter", () => lock.setUnlocked(true));
      el.addEventListener("focus", () => lock.setUnlocked(true));
      el.addEventListener("mouseleave", () => lock.setUnlocked(false));
      el.addEventListener("blur", () => lock.setUnlocked(false));
    });
  }

  // Scroll reveals.
  const io = new IntersectionObserver(entries => entries.forEach(entry => {
    if (entry.isIntersecting) { entry.target.classList.add("in"); io.unobserve(entry.target); }
  }), {threshold: .18});
  document.querySelectorAll(".reveal").forEach(el => io.observe(el));

  // Leaving the page: a short "decrypting" curtain, then navigate.
  const curtain = document.createElement("div");
  curtain.className = "page-exit";
  curtain.innerHTML = "<p>DECRYPTING…</p>";
  document.body.append(curtain);
  function go(href) {
    if (reduced()) { location.href = href; return; }
    curtain.classList.add("on");
    setTimeout(() => { location.href = href; }, 380);
  }
  document.getElementById("start-learning")?.addEventListener("click", () => go("/login?mode=register"));
  document.querySelectorAll("[data-href]").forEach(el => el.addEventListener("click", () => go(el.dataset.href)));
  document.querySelectorAll('a[href^="/login"]').forEach(link => link.addEventListener("click", event => {
    if (event.metaKey || event.ctrlKey || event.shiftKey) return;
    event.preventDefault();
    go(link.getAttribute("href"));
  }));
  window.addEventListener("pageshow", () => curtain.classList.remove("on"));

  window.setTimeout(() => window.Caesar?.say("<b>Khoor!</b> That's \"hello\" in Caesar cipher. New here? Hit <b>Start learning</b>.", "happy", {hold: 9000}), 1800);
})();
