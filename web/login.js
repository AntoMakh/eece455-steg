/* Login is a separate page; successful authentication opens the workspace. */
(() => {
  "use strict";
  const el = id => document.getElementById(id);
  let registering = false;
  function status(message, error = false) {
    el("account-status").textContent = message;
    el("account-status").classList.toggle("error", error);
  }
  function mode(create) {
    registering = create;
    el("account-signin-tab").setAttribute("aria-pressed", String(!create));
    el("account-register-tab").setAttribute("aria-pressed", String(create));
    el("account-name-label").hidden = !create;
    el("account-name").required = create;
    el("account-password").autocomplete = create ? "new-password" : "current-password";
    el("account-title").textContent = create ? "Create your account" : "Sign in to Lackrypt";
    el("account-kicker").textContent = create ? "New agent" : "Sign in";
    el("account-description").textContent = create ? "Pick a username your teammates can find. You'll start with the course." : "Your course, chats, gallery, and tools in one place.";
    el("account-submit").textContent = create ? "Create account" : "Sign in";
    document.title = (create ? "Create account" : "Sign in") + " · Lackrypt";
    status(create ? "Usernames use 3–24 letters, numbers, or underscores." : "");
  }
  el("account-signin-tab").addEventListener("click", () => mode(false));
  el("account-register-tab").addEventListener("click", () => mode(true));
  el("account-show-password").addEventListener("click", () => {
    const show = el("account-password").type === "password";
    el("account-password").type = show ? "text" : "password";
    el("account-show-password").textContent = show ? "HIDE" : "SHOW";
    el("account-show-password").setAttribute("aria-label", show ? "Hide password" : "Show password");
    el("account-show-password").setAttribute("aria-pressed", String(show));
  });
  el("account-form").addEventListener("submit", async event => {
    event.preventDefault();
    if (el("account-fields").disabled) return;
    const data = {username: el("account-username").value.trim(), password: el("account-password").value};
    if (registering) data.display_name = el("account-name").value.trim();
    el("account-fields").disabled = true;
    status(registering ? "Creating your account…" : "Signing in…");
    try {
      const response = await fetch(registering ? "/api/account/register" : "/api/account/login", {
        method: "POST", credentials: "same-origin",
        headers: {"Content-Type": "application/json", "X-Lackrypt-Client": "web"},
        body: JSON.stringify(data),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || "Sign-in could not be completed.");
      el("account-password").value = "";
      status(registering ? "Account created. Opening the course…" : "Access granted.");
      await transition(registering ? "ACCOUNT CREATED" : "ACCESS GRANTED");
      location.replace(registering ? "/app#learn" : "/app");
    } catch (error) {
      status(error instanceof TypeError ? "Cannot reach the server. Check that Lackrypt is running." : error.message, true);
      el("account-fields").disabled = false;
    }
  });
  // A short "access granted" curtain before entering the workspace.
  function transition(label) {
    if (window.LackryptHUD?.reducedMotion?.()) return Promise.resolve();
    const curtain = document.createElement("div");
    curtain.className = "page-exit";
    curtain.innerHTML = `<p>${label}</p>`;
    document.body.append(curtain);
    requestAnimationFrame(() => curtain.classList.add("on"));
    return new Promise(resolve => setTimeout(resolve, 650));
  }
  const canvas = el("ascii-lock");
  if (canvas && window.LackryptASCII) {
    const lock = window.LackryptASCII.create(canvas, {cols: 70, rows: 30, fontSize: 12});
    el("account-form").addEventListener("focusin", () => lock.setUnlocked(true));
    el("account-form").addEventListener("focusout", () => lock.setUnlocked(false));
  }
  mode(new URLSearchParams(location.search).get("mode") === "register");
  if (new URLSearchParams(location.search).get("error") === "session") status("Please sign in again to verify your workspace session.", true);
})();
