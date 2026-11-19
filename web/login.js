/* Login is a separate page; successful authentication enters the chosen workspace. */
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
    el("account-description").textContent = create ? "Create your profile and choose how to enter the website." : "Choose Sender or Receiver, then sign in to your workspace.";
    el("account-submit").textContent = create ? "Create account →" : "Enter workspace →";
    document.title = (create ? "Create account" : "Sign in") + " · Lackrypt";
    status(create ? "Usernames use 3–24 letters, numbers, or underscores." : "Choose Sender or Receiver to continue.");
  }
  el("account-signin-tab").addEventListener("click", () => mode(false));
  el("account-register-tab").addEventListener("click", () => mode(true));
  el("account-show-password").addEventListener("click", () => {
    const show = el("account-password").type === "password";
    el("account-password").type = show ? "text" : "password";
    el("account-show-password").textContent = show ? "Hide" : "Show";
    el("account-show-password").setAttribute("aria-label", show ? "Hide password" : "Show password");
    el("account-show-password").setAttribute("aria-pressed", String(show));
  });
  el("account-form").addEventListener("submit", async event => {
    event.preventDefault();
    if (el("account-fields").disabled) return;
    const role = document.querySelector('input[name="account-role"]:checked').value;
    const data = {username: el("account-username").value.trim(), password: el("account-password").value, role};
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
      location.replace("/app#" + result.user.role);
    } catch (error) {
      status(error instanceof TypeError ? "Cannot reach the server. Check that Lackrypt is running." : error.message, true);
      el("account-fields").disabled = false;
    }
  });
  mode(false);
  if (new URLSearchParams(location.search).get("error") === "session") status("Please sign in again to verify your workspace session.", true);
})();
