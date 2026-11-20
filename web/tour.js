/* Caesar's guided tour: a moving spotlight across the real pages, with short notes. */
(() => {
  "use strict";
  const STEPS = [
    {hash: "#studio", target: ".main-nav", title: "Your map", text: "Five places: <b>Learn</b> the ideas, hide and reveal in the <b>Studio</b>, talk in <b>Chats</b>, keep images in the <b>Gallery</b>, and <b>Analyze</b> suspicious files."},
    {hash: "#studio", target: "#image-carrier", title: "1 · Pick a carrier", text: "Upload a picture, use the sample, or let the diffusion model generate one. Diffusion and Layered modes skip this step: they make a new image for you."},
    {hash: "#studio", target: ".method-field", title: "2 · Choose how to hide", text: "LSB, Fourier, zero-width text, diffusion, or layered. Each one is a lesson in the course."},
    {hash: "#studio", target: "#hide-submit", title: "3 · Encrypt and hide", text: "Lackrypt encrypts your message with a fresh key, then hides it. You get a stego file and a <b>recovery key</b>."},
    {hash: "#studio/reveal", target: "#recover-form", title: "Reveal", text: "Drop the original file and paste its key. Lackrypt tries the right decoder and tells you which method was used."},
    {hash: "#chats", target: ".chat-people-panel", title: "Pick a teammate", text: "Everyone on the server is here, online first. Unread messages show a pink count."},
    {hash: "#chats", target: ".chat-composer", title: "Send it, then send the key", text: "Attach your stego image or press <b>Hide a secret</b>. Send the key as its own message, the way a real covert channel would."},
    {hash: "#gallery", target: "#gallery-root", title: "Your gallery", text: "Every image you send or receive lands here, ready to reveal or analyze."},
    {hash: "#analyze", target: "#image-analysis-form", title: "Analyze without a key", text: "Check any image for known formats and statistical fingerprints. The diffusion check runs the model backwards."},
    {hash: null, target: ".caesar-button", title: "And me", text: "Click me any time. I can hide a message for you, reveal one and tell you the method, or take you anywhere."},
  ];

  let index = 0, active = false, hole, card, onKey, onResize;

  function el(tag, cls, html = "") { const n = document.createElement(tag); n.className = cls; n.innerHTML = html; return n; }

  function place() {
    const step = STEPS[index];
    const target = document.querySelector(step.target);
    if (!target) return;
    const r = target.getBoundingClientRect(), pad = 8;
    Object.assign(hole.style, { top: r.top - pad + "px", left: r.left - pad + "px", width: r.width + pad * 2 + "px", height: r.height + pad * 2 + "px" });
    const cw = Math.min(360, window.innerWidth - 32), ch = card.offsetHeight || 200;
    let top = r.bottom + 18, left = Math.min(Math.max(16, r.left), window.innerWidth - cw - 16);
    if (top + ch > window.innerHeight - 16) top = r.top - ch - 18;
    if (top < 16) { top = Math.min(window.innerHeight - ch - 16, Math.max(16, r.top + 16)); left = r.right + 18 + cw < window.innerWidth ? r.right + 18 : Math.max(16, r.left - cw - 18); }
    Object.assign(card.style, { top: top + "px", left: left + "px", width: cw + "px" });
  }

  async function show(i) {
    index = Math.max(0, Math.min(STEPS.length - 1, i));
    const step = STEPS[index];
    if (step.hash && location.hash !== step.hash) {
      location.hash = step.hash;
      await new Promise(resolve => setTimeout(resolve, 520));
    }
    const target = document.querySelector(step.target);
    target?.scrollIntoView({behavior: window.LackryptHUD?.reducedMotion() ? "auto" : "smooth", block: "center"});
    card.innerHTML = `
      <p class="tour-step">STEP ${index + 1} / ${STEPS.length}</p>
      <h3>${step.title}</h3><p>${step.text}</p>
      <div class="tour-dots">${STEPS.map((_, k) => `<i class="${k === index ? "on" : k < index ? "done" : ""}"></i>`).join("")}</div>
      <div class="tour-actions"><button type="button" class="ghost-button" data-act="skip">Skip tour</button>
        <span><button type="button" class="button" data-act="back" ${index === 0 ? "disabled" : ""}>Back</button>
        <button type="button" class="button tour-next" data-act="next">${index === STEPS.length - 1 ? "Finish" : "Next"}</button></span></div>`;
    card.classList.remove("tour-in"); void card.offsetWidth; card.classList.add("tour-in");
    setTimeout(place, 380);
    place();
    window.Caesar?.setExpression(index === STEPS.length - 1 ? "happy" : "focused");
    card.querySelector(".tour-next").focus({preventScroll: true});
  }

  function end(completed) {
    if (!active) return;
    active = false;
    hole.remove(); card.remove();
    document.removeEventListener("keydown", onKey);
    window.removeEventListener("resize", onResize);
    window.removeEventListener("scroll", onResize, true);
    window.Caesar?.setExpression("idle");
    window.LackryptCourse?.save?.({tour_done: true});
    if (completed) window.Caesar?.say("That's the lab. <b>Veni, vidi, encrypti.</b> Click me whenever you need a hand.", "happy", {hold: 6000});
  }

  function start() {
    if (active) return;
    active = true;
    window.Caesar?.close?.();
    hole = el("div", "tour-hole");
    card = el("div", "tour-card");
    card.setAttribute("role", "dialog");
    card.setAttribute("aria-label", "Guided tour");
    document.body.append(hole, card);
    card.addEventListener("click", event => {
      const act = event.target.closest("[data-act]")?.dataset.act;
      if (act === "next") index === STEPS.length - 1 ? end(true) : show(index + 1);
      if (act === "back") show(index - 1);
      if (act === "skip") end(false);
    });
    onKey = event => {
      if (event.key === "Escape") end(false);
      if (event.key === "ArrowRight") index === STEPS.length - 1 ? end(true) : show(index + 1);
      if (event.key === "ArrowLeft") show(index - 1);
    };
    onResize = () => requestAnimationFrame(place);
    document.addEventListener("keydown", onKey);
    window.addEventListener("resize", onResize);
    window.addEventListener("scroll", onResize, true);
    show(0);
  }

  window.LackryptTour = { start, end, get active() { return active; } };
})();
