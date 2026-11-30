/* Accounts, private chats, and the gallery. Server-side storage; no third-party chat service. */
(() => {
  "use strict";
  const el = id => document.getElementById(id);
  const KEY_PATTERN = /^\s*(hd-(?:bedroom|face|church):[0-9a-fA-F]{64}|[0-9a-fA-F]{64}|[A-Za-z0-9_-]{43})\s*$/;
  const state = {
    user: null, csrf: "", peer: null, peerStatus: null, messages: new Map(), rendered: new Set(),
    directory: [], attachment: null, queuedFile: false, pendingKey: "", keyHintFor: null,
    epoch: 0, sending: false, polling: false, pollError: "", hasEarlier: false, loading: false, lastSynced: 0,
    lastRead: 0, typingSentAt: 0, typingActive: false, galleryFilter: "all", gallery: [],
  };
  const api = window.LackryptAccounts = {
    get csrf() { return state.csrf; },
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

  /* ------------------------------------------------------------ helpers */
  function notice(id, message, error = false) {
    el(id).textContent = message;
    el(id).classList.toggle("error", error);
  }
  function workspaceError(error) {
    el("workspace-status").hidden = false;
    notice("workspace-status", error.message, true);
  }
  async function request(path, data) {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), data === undefined ? 10000 : 60000);
    const options = data === undefined ? {} : {
      method: "POST", headers: {"Content-Type": "application/json", "X-Lackrypt-Client": "web"},
      body: JSON.stringify(data),
    };
    try {
      let response;
      try { response = await api.fetch(path, {...options, signal: controller.signal, cache: "no-store"}); }
      catch { throw new Error(data === undefined
        ? "Cannot reach Lackrypt. Check your connection. Chat updates will retry automatically."
        : "The request did not complete. Check the conversation before sending again."); }
      let result;
      try { result = await response.json(); }
      catch { throw new Error("The server returned an unreadable response. Please try again."); }
      if (!response.ok) throw new Error(result.error || "The request could not be completed.");
      return result;
    } finally { clearTimeout(timeout); }
  }
  function create(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
  }
  function svg(paths) {
    const span = create("span", undefined, "ico");
    span.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true">${paths}</svg>`;
    return span;
  }
  function initials(user) {
    return user.display_name.trim().split(/\s+/).slice(0, 2).map(part => Array.from(part)[0]).join("").toUpperCase();
  }
  function avatar(user, online) {
    const node = create("span", initials(user), "chat-avatar");
    if (online !== undefined) {
      const dot = create("i", undefined, "presence" + (online ? " on" : ""));
      dot.setAttribute("aria-hidden", "true");
      node.append(dot);
    }
    return node;
  }
  function ago(iso) {
    if (!iso) return "never active";
    const seconds = Math.max(0, (Date.now() - new Date(iso)) / 1000);
    if (seconds < 90) return "active just now";
    if (seconds < 3600) return `active ${Math.round(seconds / 60)} min ago`;
    if (seconds < 86400) return `active ${Math.round(seconds / 3600)} h ago`;
    return `active ${Math.round(seconds / 86400)} d ago`;
  }
  const onChats = () => location.hash === "#chats";
  async function originalFile(file) {
    const response = await api.fetch(file.url);
    if (!response.ok) throw new Error("Could not load the original file.");
    return new File([await response.blob()], file.name, {type: file.mime});
  }

  /* ------------------------------------------------------------ session */
  async function signedIn(session) {
    state.user = session.user;
    state.csrf = session.csrf;
    el("account-identity").textContent = "@" + state.user.username;
    try {
      const {progress} = await request("/api/account/progress");
      window.LackryptCourse?.init(progress, async update => {
        try { return (await request("/api/account/progress", update)).progress; }
        catch (error) { workspaceError(error); return null; }
      });
    } catch (error) { workspaceError(error); }
    window.LackryptRelay.route();
    document.body.dataset.auth = "ready";
    await refreshDirectory();
    if (location.hash === "#gallery") loadGallery();
  }
  async function signOut() {
    el("account-logout").disabled = true;
    try { await request("/api/account/logout", {}); location.replace("/"); }
    catch (error) { el("account-logout").disabled = false; workspaceError(error); }
  }
  el("account-logout").addEventListener("click", signOut);

  /* ------------------------------------------------------------ people */
  function personButton(person) {
    const button = create("button", undefined, "chat-person");
    button.type = "button";
    button.setAttribute("aria-current", String(state.peer?.id === person.id));
    button.append(avatar(person, person.online));
    const labels = create("span", undefined, "chat-person-text");
    labels.append(create("strong", person.display_name), create("small", person.online ? "online · @" + person.username : ago(person.last_seen)));
    button.append(labels);
    if (person.unread) {
      const badge = create("span", String(person.unread), "badge-count");
      badge.setAttribute("aria-label", person.unread + " unread");
      button.append(badge);
    }
    button.addEventListener("click", () => openConversation(person));
    return button;
  }
  function renderDirectory() {
    const container = el("chat-directory");
    const filter = el("chat-filter").value.trim().toLowerCase();
    const people = state.directory.filter(p => !filter || p.username.includes(filter) || p.display_name.toLowerCase().includes(filter));
    container.replaceChildren();
    const online = people.filter(p => p.online), offline = people.filter(p => !p.online);
    for (const [label, group] of [["ONLINE · " + online.length, online], ["OFFLINE", offline]]) {
      if (!group.length) continue;
      container.append(create("p", label, "chat-group"));
      for (const person of group) container.append(personButton(person));
    }
    if (!people.length) container.append(create("p", state.directory.length ? "Nobody matches that search." : "No one else has signed up yet. Ask a teammate to create an account.", "hint"));
    const unread = state.directory.reduce((sum, p) => sum + (p.id === state.peer?.id && onChats() ? 0 : p.unread), 0);
    el("chats-unread").hidden = !unread;
    el("chats-unread").textContent = unread;
  }
  async function refreshDirectory() {
    try {
      state.directory = (await request("/api/chat/directory")).people;
      renderDirectory();
    } catch (error) { notice("chat-status", error.message, true); }
  }
  el("chat-filter").addEventListener("input", renderDirectory);

  /* ------------------------------------------------------------ conversation */
  function updateComposer() {
    el("chat-compose-fields").disabled = !state.peer || state.sending || state.loading;
    el("chat-staged").hidden = !state.attachment;
    el("chat-staged-name").textContent = state.attachment
      ? "Attached: " + state.attachment.name + " · " + (state.attachment.size / 1024).toFixed(1) + " KiB" : "";
    el("chat-key-hint").hidden = !(state.pendingKey && state.keyHintFor && state.keyHintFor === state.peer?.id);
  }
  function updateHeader() {
    if (!state.peer) return;
    const s = state.peerStatus;
    el("chat-peer-detail").textContent = s?.typing ? "typing…" : s?.online ? "● online" : "@" + state.peer.username + " · " + ago(s?.last_seen);
    el("chat-peer-detail").classList.toggle("online", Boolean(s?.online));
  }

  async function openConversation(person) {
    if (state.sending || !state.user || state.peer?.id === person.id) return;
    const epoch = ++state.epoch;
    state.peer = person;
    state.peerStatus = {online: person.online, last_seen: person.last_seen, typing: false, peer_read_id: 0};
    state.messages.clear();
    state.rendered.clear();
    state.lastSynced = 0; state.lastRead = 0; state.hasEarlier = false; state.loading = true;
    el("chat-text").value = "";
    if (!state.queuedFile) state.attachment = null;
    el("chat-file").value = "";
    updateComposer();
    renderDirectory();
    el("chat-peer").textContent = person.display_name;
    el("chat-avatar").replaceChildren(document.createTextNode(initials(person)));
    updateHeader();
    el("chat-typing").hidden = true;
    el("chat-messages").replaceChildren(create("p", "Opening your conversation…", "hint chat-loading"));
    el("chat-older").hidden = true;
    notice("chat-status", "");
    try {
      const result = await request("/api/chat/messages?with=" + encodeURIComponent(person.id));
      if (state.epoch !== epoch) return;
      for (const message of result.messages) { state.messages.set(message.id, message); state.rendered.add(message.id); }
      state.lastSynced = Math.max(0, ...result.messages.map(m => m.id));
      state.hasEarlier = result.has_more;
      renderMessages(true);
      pollStatus();
    } catch (error) {
      if (state.epoch === epoch) {
        el("chat-messages").replaceChildren(create("p", "This conversation could not be loaded. Select it again to retry.", "hint"));
        notice("chat-status", error.message, true);
        state.peer = null;
      }
    } finally {
      if (state.epoch === epoch) {
        state.loading = false;
        updateComposer();
        if (state.peer) { el("chat-text").focus(); pollMessages(); }
      }
    }
  }

  function keyBubble(key) {
    const box = create("div", undefined, "key-card");
    const head = create("div", undefined, "key-head");
    head.append(svg('<circle cx="8" cy="14" r="4"/><path d="M11 11l8-8M16 6l3 3M14 8l2 2"/>'), create("strong", "RECOVERY KEY"));
    const masked = key.slice(0, 6) + "••••••••" + key.slice(-4);
    const value = create("code", masked, "key-value");
    const actions = create("div", undefined, "key-actions");
    const show = create("button", "Show", "button");
    show.type = "button";
    show.addEventListener("click", () => {
      const reveal = show.textContent === "Show";
      value.textContent = reveal ? key : masked;
      show.textContent = reveal ? "Hide" : "Show";
    });
    const copy = create("button", "Copy key", "button");
    copy.type = "button";
    copy.addEventListener("click", async () => {
      try { await navigator.clipboard.writeText(key); copy.textContent = "Copied ✓"; }
      catch { value.textContent = key; show.textContent = "Hide"; copy.textContent = "Select and copy"; }
      setTimeout(() => { copy.textContent = "Copy key"; }, 2200);
    });
    actions.append(show, copy);
    box.append(head, value, actions, create("small", "Paste it in Studio → Reveal with the image it belongs to.", "key-note"));
    return box;
  }

  function attachmentCard(message, mine) {
    const file = message.attachment;
    const card = create("div", undefined, "chat-file-card");
    if (file.mime.startsWith("image/")) {
      const preview = create("img");
      preview.src = file.url + "?preview=1";
      preview.alt = "Image: " + file.name;
      preview.loading = "lazy";
      card.append(preview);
    } else {
      card.append(create("div", "TXT · " + file.name, "file-chip"));
    }
    const meta = create("div", undefined, "file-meta");
    if (file.mime === "image/png" || file.mime === "text/plain") {
      const tag = create("span", undefined, "lock-chip");
      tag.append(svg('<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>'), document.createTextNode(mine ? "Original file" : "May hide a message"));
      meta.append(tag);
    }
    const actions = create("div", undefined, "file-actions");
    if (file.mime === "image/png" || file.mime === "text/plain") {
      const reveal = create("button", "Reveal", "button reveal-btn");
      reveal.type = "button";
      reveal.addEventListener("click", async () => {
        reveal.disabled = true;
        try { await window.LackryptRelay.receive(await originalFile(file)); }
        catch (error) { notice("chat-status", error.message, true); }
        finally { reveal.disabled = false; }
      });
      actions.append(reveal);
    }
    if (file.mime.startsWith("image/")) {
      const analyze = create("button", "Analyze", "button");
      analyze.type = "button";
      analyze.addEventListener("click", async () => {
        try { window.LackryptRelay.analyze(await originalFile(file)); }
        catch (error) { notice("chat-status", error.message, true); }
      });
      actions.append(analyze);
    }
    const download = create("a", "Download", "button");
    download.href = file.url;
    download.download = file.name;
    actions.append(download);
    meta.append(actions);
    card.append(meta);
    return card;
  }

  function messageNode(message, previous) {
    const mine = message.sender_id === state.user.id;
    const node = create("article", undefined, "chat-bubble" + (mine ? " mine" : ""));
    const grouped = previous && previous.sender_id === message.sender_id &&
      new Date(message.created_at) - new Date(previous.created_at) < 5 * 60 * 1000;
    if (grouped) node.classList.add("grouped");
    node.setAttribute("aria-label", mine ? "Your message" : "Message from " + state.peer.display_name);
    const keyMatch = message.text && !message.attachment && message.text.match(KEY_PATTERN);
    if (keyMatch) { node.classList.add("is-key"); node.append(keyBubble(keyMatch[1])); }
    else if (message.text) node.append(create("p", message.text));
    if (message.attachment) { node.classList.add("has-file"); node.append(attachmentCard(message, mine)); }
    const date = new Date(message.created_at);
    const time = create("time", date.toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"}));
    time.dateTime = message.created_at;
    node.append(time);
    if (!state.rendered.has(message.id)) { node.classList.add("enter"); state.rendered.add(message.id); }
    return node;
  }

  function dayLabel(date) {
    const today = new Date(); today.setHours(0, 0, 0, 0);
    const day = new Date(date); day.setHours(0, 0, 0, 0);
    const diff = Math.round((today - day) / 86400000);
    return diff === 0 ? "TODAY" : diff === 1 ? "YESTERDAY" : day.toLocaleDateString([], {month: "short", day: "numeric"}).toUpperCase();
  }

  function renderMessages(scroll = false) {
    const area = el("chat-messages");
    const nearBottom = area.scrollHeight - area.scrollTop - area.clientHeight < 120;
    area.replaceChildren();
    const sorted = [...state.messages.values()].sort((a, b) => a.id - b.id);
    let previous = null, lastDay = "";
    for (const message of sorted) {
      const day = dayLabel(message.created_at);
      if (day !== lastDay) { area.append(create("p", day, "chat-day")); lastDay = day; previous = null; }
      area.append(messageNode(message, previous));
      previous = message;
    }
    // "Seen" under my latest message once the other person has read it.
    const mine = sorted.filter(m => m.sender_id === state.user.id);
    const last = mine[mine.length - 1];
    if (last && state.peerStatus?.peer_read_id >= last.id) {
      const nodes = area.querySelectorAll(".chat-bubble.mine");
      nodes[nodes.length - 1]?.append(create("span", "seen", "seen-mark"));
    }
    if (!sorted.length) {
      const empty = create("div", undefined, "chat-empty");
      empty.append(create("h3", "Say hello to " + state.peer.display_name + "."),
        create("p", "Send a message, attach an image, or press Hide a secret to make a stego image first."));
      area.append(empty);
    }
    el("chat-older").hidden = !state.hasEarlier;
    if (scroll || nearBottom) area.scrollTo({top: area.scrollHeight, behavior: scroll ? "auto" : "smooth"});
    renderShared(sorted);
    markRead(sorted);
  }

  function renderShared(sorted) {
    const box = el("chat-shared");
    box.replaceChildren();
    const images = sorted.filter(m => m.attachment?.mime.startsWith("image/")).reverse();
    el("chat-side-note").textContent = images.length ? `${images.length} image${images.length === 1 ? "" : "s"} with ${state.peer.display_name}.` : "No images shared yet.";
    for (const message of images.slice(0, 12)) {
      const thumb = create("button", undefined, "shared-thumb");
      thumb.type = "button";
      thumb.title = message.attachment.name;
      const img = create("img"); img.src = message.attachment.url + "?preview=1"; img.alt = message.attachment.name; img.loading = "lazy";
      thumb.append(img, create("span", message.sender_id === state.user.id ? "sent" : "received"));
      thumb.addEventListener("click", () => {
        const bubble = [...el("chat-messages").querySelectorAll(".chat-bubble")].find(b => b.querySelector(`img[alt="Image: ${CSS.escape(message.attachment.name)}"]`));
        bubble?.scrollIntoView({behavior: "smooth", block: "center"});
        bubble?.classList.add("flash");
        setTimeout(() => bubble?.classList.remove("flash"), 1200);
      });
      box.append(thumb);
    }
  }

  async function markRead(sorted) {
    if (!state.peer || !onChats() || document.hidden) return;
    const latest = Math.max(0, ...sorted.filter(m => m.sender_id === state.peer.id).map(m => m.id));
    if (latest <= state.lastRead) return;
    state.lastRead = latest;
    try { await request("/api/chat/read", {peer_id: state.peer.id, last_id: latest}); refreshDirectory(); }
    catch { state.lastRead = 0; }
  }

  el("chat-older").addEventListener("click", async () => {
    if (!state.peer || !state.messages.size || state.loading) return;
    const epoch = state.epoch, area = el("chat-messages"), previous = area.scrollHeight;
    el("chat-older").disabled = true;
    try {
      const first = Math.min(...state.messages.keys());
      const result = await request("/api/chat/messages?with=" + encodeURIComponent(state.peer.id) + "&before=" + first);
      if (epoch !== state.epoch) return;
      for (const message of result.messages) { state.messages.set(message.id, message); state.rendered.add(message.id); }
      state.hasEarlier = result.has_more;
      renderMessages(false);
      area.scrollTop = area.scrollHeight - previous;
    } catch (error) { notice("chat-status", error.message, true); }
    finally { el("chat-older").disabled = false; }
  });

  /* ------------------------------------------------------------ composing */
  function stageFile(file, exported = false) {
    if (file.size > 12 * 1024 * 1024 || !/\.(png|jpe?g|webp|txt)$/i.test(file.name)) throw new Error("Attach a PNG, JPEG, WebP, or TXT file up to 12 MiB.");
    state.attachment = file;
    state.queuedFile = exported;
    updateComposer();
  }
  function composeFile(file, key = "") {
    try {
      stageFile(file, true);
      state.pendingKey = key || "";
      state.keyHintFor = null;
      location.hash = "#chats";
      notice("chat-status", state.peer ? "Stego file attached for " + state.peer.display_name + ". Press send, then send the key separately." : "Stego file attached. Pick who to send it to.");
      if (state.peer) el("chat-text").focus();
    } catch (error) { notice("chat-status", error.message, true); location.hash = "#chats"; }
  }
  el("chat-file").addEventListener("change", () => {
    const file = el("chat-file").files[0];
    if (!file) return;
    try { stageFile(file); notice("chat-status", "File attached. Its bytes are sent unchanged."); }
    catch (error) { notice("chat-status", error.message, true); }
    el("chat-file").value = "";
  });
  el("chat-remove-file").addEventListener("click", () => { state.attachment = null; state.queuedFile = false; updateComposer(); notice("chat-status", "Attachment removed."); });
  el("chat-insert-key").addEventListener("click", () => {
    el("chat-text").value = state.pendingKey;
    state.pendingKey = ""; state.keyHintFor = null;
    updateComposer();
    el("chat-text").focus();
    notice("chat-status", "Key inserted. Press send when you are ready.");
  });
  el("chat-hide-secret").addEventListener("click", () => {
    location.hash = "#studio";
    window.Caesar?.say("Hide your message here. When it's ready, press <b>Send in chat</b> to return to this conversation.", "focused", {hold: 10000});
  });

  // Auto-grow the message box and signal typing to the other person.
  const text = el("chat-text");
  text.addEventListener("input", () => {
    text.style.height = "auto";
    text.style.height = Math.min(text.scrollHeight, 160) + "px";
    if (!state.peer) return;
    const active = Boolean(text.value.trim());
    if (active && (!state.typingActive || Date.now() - state.typingSentAt > 2500)) sendTyping(true);
    else if (!active && state.typingActive) sendTyping(false);
  });
  text.addEventListener("blur", () => { if (state.typingActive) sendTyping(false); });
  text.addEventListener("keydown", event => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) { event.preventDefault(); el("chat-form").requestSubmit(); }
  });
  async function sendTyping(active) {
    if (!state.peer) return;
    state.typingActive = active; state.typingSentAt = Date.now();
    try { await request("/api/chat/typing", {recipient_id: state.peer.id, active}); } catch { /* typing is best effort */ }
  }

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
    const body = text.value;
    if (!body.trim() && !state.attachment) { notice("chat-status", "Write a message or attach a file.", true); return; }
    state.sending = true;
    updateComposer();
    el("chat-send").classList.add("sending");
    notice("chat-status", "Sending…");
    try {
      const data = {recipient_id: state.peer.id, text: body};
      const sentExport = Boolean(state.attachment) && state.queuedFile;
      if (state.attachment) data.attachment = {name: state.attachment.name, data: await fileData(state.attachment)};
      const result = await request("/api/chat/send", data);
      state.messages.set(result.message.id, result.message);
      text.value = ""; text.style.height = "auto";
      if (sentExport && state.pendingKey) state.keyHintFor = state.peer.id;
      state.attachment = null; state.queuedFile = false;
      renderMessages(true);
      notice("chat-status", state.keyHintFor ? "Image sent. Now send its key in a separate message." : "Sent.");
      sendTyping(false);
      refreshDirectory();
    } catch (error) { notice("chat-status", error.message, true); }
    finally { state.sending = false; el("chat-send").classList.remove("sending"); updateComposer(); }
  });

  /* ------------------------------------------------------------ live updates */
  async function pollMessages() {
    if (!state.user || state.polling || document.hidden || !onChats() || !state.peer || state.loading) return;
    state.polling = true;
    const epoch = state.epoch;
    try {
      let after = state.lastSynced;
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
        if (changed) { state.peerStatus.typing = false; showTyping(); renderMessages(); }
        if (!result.has_more || !result.messages.length) break;
      }
      if (state.pollError && el("chat-status").textContent === state.pollError) notice("chat-status", "");
      state.pollError = "";
    } catch (error) { state.pollError = error.message; notice("chat-status", error.message, true); }
    finally { state.polling = false; }
  }
  function showTyping() {
    const typing = Boolean(state.peerStatus?.typing && state.peer);
    el("chat-typing").hidden = !typing;
    if (typing) el("chat-typing-label").textContent = state.peer.display_name + " is typing…";
    updateHeader();
  }
  async function pollStatus() {
    if (!state.user || !state.peer || document.hidden || !onChats()) return;
    const epoch = state.epoch;
    try {
      const status = await request("/api/chat/status?with=" + encodeURIComponent(state.peer.id));
      if (epoch !== state.epoch) return;
      const seenChanged = status.peer_read_id !== state.peerStatus?.peer_read_id;
      state.peerStatus = status;
      showTyping();
      if (seenChanged) renderMessages();
    } catch { /* status is best effort */ }
  }
  setInterval(pollMessages, 1800);
  setInterval(pollStatus, 1500);
  setInterval(() => { if (state.user && !document.hidden) refreshDirectory(); }, 5000);
  function syncChat() {
    if (!state.user || document.hidden) return;
    refreshDirectory();
    if (onChats()) { pollMessages(); pollStatus(); }
  }
  window.addEventListener("online", syncChat);
  window.addEventListener("focus", syncChat);
  window.addEventListener("pageshow", syncChat);
  document.addEventListener("visibilitychange", syncChat);
  window.addEventListener("hashchange", () => {
    syncChat();
    if (location.hash === "#gallery") loadGallery();
  });

  /* ------------------------------------------------------------ gallery */
  async function loadGallery() {
    const root = el("gallery-root");
    if (!state.user) return;
    if (!state.gallery.length) root.replaceChildren(create("p", "Loading your images…", "hint"));
    try {
      state.gallery = (await request("/api/chat/gallery")).images;
      renderGallery();
    } catch (error) { root.replaceChildren(create("p", error.message, "status error")); }
  }
  function renderGallery() {
    const root = el("gallery-root");
    root.replaceChildren();
    const items = state.gallery.filter(item => state.galleryFilter === "all" || item.direction === state.galleryFilter);
    if (!items.length) {
      const empty = create("div", undefined, "gallery-empty hud");
      empty.append(create("h2", state.gallery.length ? "Nothing here yet." : "Your gallery is empty."),
        create("p", "Images you send or receive in Chats appear here, ready to reveal or analyze."));
      const go = create("a", "Open chats", "button");
      go.href = "#chats";
      empty.append(go);
      root.append(empty);
      window.LackryptHUD?.frame(root);
      return;
    }
    items.forEach((item, index) => {
      const card = create("article", undefined, "gallery-card");
      card.style.animationDelay = Math.min(index * 40, 400) + "ms";
      const img = create("img"); img.src = item.attachment.url + "?preview=1"; img.alt = item.attachment.name; img.loading = "lazy";
      const tag = create("span", item.direction === "sent" ? "SENT" : "RECEIVED", "gallery-tag " + item.direction);
      const info = create("div", undefined, "gallery-info");
      info.append(create("strong", (item.direction === "sent" ? "To " : "From ") + item.peer.display_name),
        create("small", new Date(item.created_at).toLocaleString([], {month: "short", day: "numeric", hour: "2-digit", minute: "2-digit"}) + " · " + item.attachment.name));
      const actions = create("div", undefined, "gallery-actions");
      if (item.attachment.mime === "image/png") {
        const reveal = create("button", "Reveal", "button reveal-btn");
        reveal.type = "button";
        reveal.addEventListener("click", async () => { try { await window.LackryptRelay.receive(await originalFile(item.attachment)); } catch (error) { workspaceError(error); } });
        actions.append(reveal);
      }
      const analyze = create("button", "Analyze", "button");
      analyze.type = "button";
      analyze.addEventListener("click", async () => { try { window.LackryptRelay.analyze(await originalFile(item.attachment)); } catch (error) { workspaceError(error); } });
      const chat = create("button", "Chat", "button");
      chat.type = "button";
      chat.addEventListener("click", () => {
        location.hash = "#chats";
        const person = state.directory.find(p => p.id === item.peer.id) || {...item.peer, online: false, unread: 0};
        openConversation(person);
      });
      actions.append(analyze, chat);
      card.append(tag, img, info, actions);
      root.append(card);
    });
  }
  el("gallery-filter").addEventListener("click", event => {
    const link = event.target.closest("a[data-filter]");
    if (!link) return;
    event.preventDefault();
    state.galleryFilter = link.dataset.filter;
    for (const a of el("gallery-filter").querySelectorAll("a")) {
      if (a === link) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
    }
    renderGallery();
  });

  /* ------------------------------------------------------------ start */
  (async () => {
    try {
      const session = await request("/api/account/me");
      if (!session.authenticated) { location.replace("/login"); return; }
      await signedIn(session);
    } catch {
      location.replace("/login?error=session");
    }
  })();
})();
