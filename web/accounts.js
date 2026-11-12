/* Real server accounts and private conversations; no third-party chat service. */
(() => {
  "use strict";
  const el = id => document.getElementById(id);
  const state = {
    user: null, csrf: "", peer: null, messages: new Map(),
    conversations: [], found: [], attachment: null, queuedFile: false,
    epoch: 0, sending: false, polling: false, hasEarlier: false, loading: false, lastSynced: 0,
  };
  const api = window.LackryptAccounts = {
    get csrf() { return state.csrf; },
    get role() { return state.user?.role; },
    composeFile,
    expire() { location.replace("/login"); },
    async fetch(path, options = {}) {
      const headers = new Headers(options.headers || {});
      if (options.method && options.method !== "GET") headers.set("X-CSRF-Token", state.csrf);
      const response = await fetch(path, {...options, headers, credentials: "same-origin"});
      if (response.status === 401 && state.user) api.expire();
      return response;
    },
  };

  function notice(id, message, error = false) {
    el(id).textContent = message;
    el(id).classList.toggle("error", error);
  }

  function workspaceError(error) {
    el("workspace-status").hidden = false;
    notice("workspace-status", error.message, true);
  }

  async function request(path, data) {
    const options = data === undefined ? {} : {
      method: "POST", headers: {"Content-Type": "application/json", "X-Lackrypt-Client": "web"},
      body: JSON.stringify(data),
    };
    let response;
    try { response = await api.fetch(path, options); }
    catch { throw new Error("Cannot reach Lackrypt. Check that the local server is running."); }
    let result;
    try { result = await response.json(); }
    catch { throw new Error("The server returned an unreadable response. Please try again."); }
    if (!response.ok) throw new Error(result.error || "The request could not be completed.");
    return result;
  }

  function create(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function initials(user) {
    return user.display_name.trim().split(/\s+/).slice(0, 2).map(part => Array.from(part)[0]).join("").toUpperCase();
  }

  async function signedIn(session) {
    state.user = session.user;
    state.csrf = session.csrf;
    const role = state.user.role;
    document.body.dataset.role = role;
    el("account-identity").textContent = "@" + state.user.username;
    el("workspace-role-label").textContent = role === "sender" ? "Sender account" : "Receiver account";
    el("messages-link").querySelector(".mode-name").textContent = role === "sender" ? "Receiver chat" : "Inbox & chat";
    el("chat-search").placeholder = role === "sender" ? "Receiver username" : "Sender username";
    el("chat-search-form").querySelector("label").textContent = role === "sender" ? "Find a receiver" : "Find a sender";
    const allowed = new Set(["#" + role, "#messages", "#image-analysis", "#text-analysis"]);
    if (!allowed.has(location.hash)) location.hash = "#" + role;
    window.LackryptRelay.route();
    document.body.dataset.auth = "ready";
    await refreshConversations();
  }

  async function signOut() {
    el("account-logout").disabled = true;
    el("account-switch-role").disabled = true;
    try { await request("/api/account/logout", {}); location.replace("/login"); }
    catch (error) {
      el("account-logout").disabled = false;
      el("account-switch-role").disabled = false;
      workspaceError(error);
    }
  }
  el("account-logout").addEventListener("click", signOut);
  el("account-switch-role").addEventListener("click", signOut);

  function personButton(user, preview) {
    const button = create("button", undefined, "chat-person");
    button.type = "button";
    button.setAttribute("aria-current", String(state.peer?.id === user.id));
    button.append(create("span", initials(user), "chat-avatar"));
    const labels = create("span");
    labels.append(create("strong", user.display_name), create("small", preview || "@" + user.username));
    button.append(labels);
    button.addEventListener("click", () => openConversation(user));
    return button;
  }

  function renderDirectory() {
    const container = el("chat-conversations");
    container.replaceChildren();
    for (const item of state.conversations) container.append(personButton(item.user, item.preview));
    if (!state.conversations.length) container.append(create("p", "No conversations yet. Find a teammate above.", "hint"));
    const results = el("chat-search-results");
    results.replaceChildren();
    for (const user of state.found) results.append(personButton(user));
  }

  async function refreshConversations() {
    try {
      const result = await request("/api/chat/conversations");
      state.conversations = result.conversations;
      renderDirectory();
    } catch (error) { notice("chat-status", error.message, true); }
  }

  el("chat-search-form").addEventListener("submit", async event => {
    event.preventDefault();
    const button = event.currentTarget.querySelector("button");
    button.disabled = true;
    try {
      const result = await request("/api/chat/people?q=" + encodeURIComponent(el("chat-search").value.trim()) + "&role=" + (state.user.role === "sender" ? "receiver" : "sender"));
      state.found = result.users;
      renderDirectory();
      notice("chat-status", state.found.length ? "Choose a person to start a private conversation." : "No username matches. Ask your teammate for their username.");
    } catch (error) { notice("chat-status", error.message, true); }
    finally { button.disabled = false; }
  });

  function updateComposer() {
    el("chat-compose-fields").disabled = !state.peer || state.sending || state.loading;
    el("chat-staged").hidden = !state.attachment;
    el("chat-staged-name").textContent = state.attachment
      ? state.attachment.name + " · " + (state.attachment.size / 1024).toFixed(1) + " KiB" : "";
  }

  async function openConversation(user) {
    if (state.sending || !state.user || state.peer?.id === user.id) return;
    const epoch = ++state.epoch;
    state.peer = user;
    state.found = [];
    el("chat-search").value = "";
    state.messages.clear();
    state.lastSynced = 0;
    state.hasEarlier = false;
    state.loading = true;
    el("chat-text").value = "";
    if (!state.queuedFile) state.attachment = null;
    el("chat-file").value = "";
    updateComposer();
    renderDirectory();
    el("chat-peer").textContent = user.display_name;
    el("chat-peer-detail").textContent = "@" + user.username + " · Private conversation";
    el("chat-avatar").textContent = initials(user);
    el("chat-messages").replaceChildren(create("p", "Opening your conversation…", "hint"));
    el("chat-older").hidden = true;
    notice("chat-status", "");
    try {
      const result = await request("/api/chat/messages?with=" + encodeURIComponent(user.id));
      if (state.epoch !== epoch) return;
      for (const message of result.messages) state.messages.set(message.id, message);
      state.lastSynced = Math.max(0, ...result.messages.map(message => message.id));
      state.hasEarlier = result.has_more;
      renderMessages(true);
    } catch (error) {
      if (state.epoch === epoch) {
        el("chat-messages").replaceChildren(create("p", "This conversation could not be loaded. Select it again to retry.", "hint"));
        notice("chat-status", error.message, true);
        state.peer = null;
      }
    } finally {
      if (state.epoch === epoch) { state.loading = false; updateComposer(); }
    }
  }

  function messageNode(message) {
    const mine = message.sender_id === state.user.id;
    const node = create("article", undefined, "chat-bubble" + (mine ? " mine" : ""));
    node.setAttribute("aria-label", mine ? "Your message" : "Message from " + state.peer.display_name);
    if (message.text) node.append(create("p", message.text));
    if (message.attachment) {
      const file = message.attachment;
      const card = create("div", undefined, "chat-file-card");
      if (file.mime.startsWith("image/")) {
        const preview = create("img");
        preview.src = file.url + "?preview=1";
        preview.alt = "Attached image: " + file.name;
        preview.loading = "lazy";
        card.append(preview);
      }
      card.append(create("strong", file.name));
      const actions = create("div", undefined, "actions");
      const download = create("a", "Download original", "button");
      download.href = file.url;
      download.download = file.name;
      actions.append(download);
      if (state.user.role === "receiver" && !mine && (file.mime === "image/png" || file.mime === "text/plain")) {
        const open = create("button", "Open in Receiver", "button");
        open.type = "button";
        open.addEventListener("click", async () => {
          open.disabled = true;
          try {
            const response = await api.fetch(file.url);
            if (!response.ok) throw new Error("Could not load the original file.");
            const original = new File([await response.blob()], file.name, {type: file.mime});
            await window.LackryptRelay.receive(original);
          } catch (error) { notice("chat-status", error.message, true); }
          finally { open.disabled = false; }
        });
        actions.append(open);
      }
      card.append(actions);
      node.append(card);
    }
    const date = new Date(message.created_at);
    const time = create("time", (mine ? "You · " : "") + date.toLocaleString([], {month:"short",day:"numeric",hour:"2-digit",minute:"2-digit"}));
    time.dateTime = message.created_at;
    node.append(time);
    return node;
  }

  function renderMessages(scroll = false) {
    const area = el("chat-messages");
    const nearBottom = area.scrollHeight - area.scrollTop - area.clientHeight < 90;
    area.replaceChildren();
    const sorted = [...state.messages.values()].sort((a, b) => a.id - b.id);
    for (const message of sorted) area.append(messageNode(message));
    if (!sorted.length) {
      const empty = create("div", undefined, "chat-empty");
      empty.append(create("span", "↗"), create("h3", "A new conversation."), create("p", "Say hello to " + state.peer.display_name + ", or attach your encrypted carrier."));
      area.append(empty);
    }
    el("chat-older").hidden = !state.hasEarlier;
    if (scroll || nearBottom) area.scrollTop = area.scrollHeight;
  }

  el("chat-older").addEventListener("click", async () => {
    if (!state.peer || !state.messages.size || state.loading) return;
    const epoch = state.epoch;
    const area = el("chat-messages");
    const previous = area.scrollHeight;
    el("chat-older").disabled = true;
    try {
      const first = Math.min(...state.messages.keys());
      const result = await request("/api/chat/messages?with=" + encodeURIComponent(state.peer.id) + "&before=" + first);
      if (epoch !== state.epoch) return;
      for (const message of result.messages) state.messages.set(message.id, message);
      state.hasEarlier = result.has_more;
      renderMessages(false);
      area.scrollTop = area.scrollHeight - previous;
    } catch (error) { notice("chat-status", error.message, true); }
    finally { el("chat-older").disabled = false; }
  });

  function stageFile(file, exported = false) {
    if (file.size > 12 * 1024 * 1024 || !/\.(png|jpe?g|webp|txt)$/i.test(file.name)) throw new Error("Attach a PNG, JPEG, WebP, or TXT file up to 12 MiB.");
    state.attachment = file;
    state.queuedFile = exported;
    updateComposer();
  }
  function composeFile(file) {
    try {
      stageFile(file, true);
      location.hash = "#messages";
      notice("chat-status", "Encrypted carrier attached. Choose your recipient, then send. The recovery key is not included.");
      if (state.peer) el("chat-text").focus();
    } catch (error) { notice("chat-status", error.message, true); location.hash = "#messages"; }
  }
  el("chat-file").addEventListener("change", () => {
    const file = el("chat-file").files[0];
    if (!file) return;
    try { stageFile(file); notice("chat-status", "Original file attached. Its bytes will be preserved."); }
    catch (error) { notice("chat-status", error.message, true); }
    el("chat-file").value = "";
  });
  el("chat-remove-file").addEventListener("click", () => { state.attachment = null; state.queuedFile = false; updateComposer(); notice("chat-status", "Attachment removed."); });

  function fileData(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result.split(",", 2)[1]);
      reader.onerror = () => reject(new Error("The attachment could not be read."));
      reader.readAsDataURL(file);
    });
  }
  el("chat-form").addEventListener("submit", async event => {
    event.preventDefault();
    if (!state.peer || state.sending || state.loading) return;
    const text = el("chat-text").value;
    if (!text.trim() && !state.attachment) { notice("chat-status", "Write a message or attach a file.", true); return; }
    state.sending = true;
    updateComposer();
    notice("chat-status", "Sending…");
    try {
      const data = {recipient_id: state.peer.id, text};
      if (state.attachment) data.attachment = {name: state.attachment.name, data: await fileData(state.attachment)};
      const result = await request("/api/chat/send", data);
      state.messages.set(result.message.id, result.message);
      el("chat-text").value = "";
      state.attachment = null;
      state.queuedFile = false;
      renderMessages(true);
      notice("chat-status", "Sent. Your recipient will see it in their conversation.");
      await refreshConversations();
    } catch (error) { notice("chat-status", error.message, true); }
    finally { state.sending = false; updateComposer(); }
  });

  async function poll() {
    if (!state.user || state.polling || document.hidden || location.hash !== "#messages") return;
    state.polling = true;
    const epoch = state.epoch;
    try {
      await refreshConversations();
      if (!state.peer || state.loading || epoch !== state.epoch) return;
      let after = state.lastSynced;
      // Drain cursor pages in order; newly received messages are never skipped.
      for (let page = 0; page < 5; page++) {
        const result = await request("/api/chat/messages?with=" + encodeURIComponent(state.peer.id) + "&after=" + after);
        if (epoch !== state.epoch) return;
        let changed = false;
        for (const message of result.messages) {
          if (!state.messages.has(message.id)) changed = true;
          state.messages.set(message.id, message);
          after = Math.max(after, message.id);
        }
        state.lastSynced = after;
        if (changed) renderMessages();
        if (!result.has_more || !result.messages.length) break;
      }
    } catch (error) { notice("chat-status", error.message, true); }
    finally { state.polling = false; }
  }
  window.addEventListener("hashchange", poll);
  setInterval(poll, 3000);

  (async () => {
    try {
      const session = await request("/api/account/me");
      if (!session.authenticated) { location.replace("/login"); return; }
      await signedIn(session);
    } catch (error) {
      location.replace("/login?error=session");
    }
  })();
})();
