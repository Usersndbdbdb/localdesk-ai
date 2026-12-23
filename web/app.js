(() => {
  "use strict";

  const state = {
    config: null,
    conversations: [],
    currentConvId: null,
    isSending: false,
    abortCtrl: null,
    searchQuery: "",
    copyUid: 0,
    lastToastMsg: "",
    lastCopyMsg: "",
    scrollRaf: 0,
    resizeRaf: 0,
    searchTimer: 0,
    activeAudio: null,
    activeAudioUrl: null,
    activeSpeakBtn: null,
    isRecording: false,
    isTranscribing: false,
    recognition: null,
    mediaRecorder: null,
    mediaStream: null,
    recordChunks: [],
    recordTimerId: 0,
    recordStartMs: 0,
    dictationBaseText: "",
    tasks: [],
    tasksFilter: "active",
  };

  const $ = (id) => document.getElementById(id);

  const els = {
    shell: $("app-shell"),
    sidebar: $("sidebar"),
    mobileBackdrop: $("mobile-backdrop"),
    convList: $("conv-list"),
    chatSearch: $("chat-search"),
    messages: $("messages"),
    emptyState: $("empty-state"),
    emptyHeading: $("empty-heading"),
    emptyKeyHint: $("empty-key-hint"),
    chatTitle: $("chat-title"),
    providerBadge: $("provider-badge"),
    ramPill: $("ram-pill"),
    toolsToggle: $("tools-toggle"),
    autoSpeakToggle: $("auto-speak-toggle"),
    tasksToggleBtn: $("tasks-toggle-btn"),
    tasksCountBadge: $("tasks-count-badge"),
    tasksPanel: $("tasks-panel"),
    tasksList: $("tasks-list"),
    closeTasksBtn: $("close-tasks-btn"),
    clearDoneTasksBtn: $("clear-done-tasks-btn"),
    clearChatBtn: $("clear-chat-btn"),
    clearAllBtn: $("clear-all-btn"),
    chatForm: $("chat-form"),
    micBtn: $("mic-btn"),
    micTimer: $("mic-timer"),
    promptInput: $("prompt-input"),
    sendBtn: $("send-btn"),
    stopBtn: $("stop-btn"),
    newChatBtn: $("new-chat-btn"),
    toggleSidebarBtn: $("toggle-sidebar-btn"),
    confirmDialog: $("confirm-dialog"),
    confirmTitle: $("confirm-title"),
    confirmMessage: $("confirm-message"),
    confirmOkBtn: $("confirm-ok-btn"),
    toastRegion: $("toast-region"),
    liveAnnouncer: $("live-announcer"),
  };

  // Fallback light-dismiss for browsers without <dialog closedby="any">
  if (!("closedBy" in HTMLDialogElement.prototype)) {
    const outside = (e, dialog) => {
      const r = dialog.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    for (const dialog of document.querySelectorAll('dialog[closedby="any"]')) {
      let pressedOutside = false;
      dialog.addEventListener("pointerdown", (e) => {
        pressedOutside = outside(e, dialog);
      });
      dialog.addEventListener("pointerup", (e) => {
        if (pressedOutside && outside(e, dialog)) dialog.close();
      });
    }
  }

  // Copy button logic (Modern Web Guidance Invoker Commands + fallback)
  const copyTimers = new WeakMap();

  function legacyCopy(text) {
    const prev = document.activeElement;
    const field = Object.assign(document.createElement("textarea"), { value: text });
    field.setAttribute("readonly", "");
    field.style.cssText = "position:fixed;inset-block-start:0;opacity:0";
    document.body.append(field);
    field.select();
    try {
      return document.execCommand("copy");
    } finally {
      field.remove();
      prev?.focus?.({ preventScroll: true });
    }
  }

  function reportCopy(button, ok) {
    const tip = button.nextElementSibling;
    clearTimeout(copyTimers.get(button));
    button.removeAttribute("data-copied");
    button.removeAttribute("data-failed");
    let message = ok ? "Copied" : "Copy failed";
    if (message === state.lastCopyMsg) message += "\u00A0";
    state.lastCopyMsg = message;
    if (tip) tip.textContent = "";
    void button.offsetWidth;
    button.setAttribute(ok ? "data-copied" : "data-failed", "");
    requestAnimationFrame(() => {
      if (tip) tip.textContent = message;
    });
    copyTimers.set(
      button,
      setTimeout(() => {
        button.removeAttribute("data-copied");
        button.removeAttribute("data-failed");
        if (tip) tip.textContent = "";
      }, 1800)
    );
  }

  async function runCopy(button, target) {
    const text = target.matches("input, textarea") ? target.value : target.innerText.trim();
    if (!text) return;
    try {
      await navigator.clipboard.writeText(text);
      reportCopy(button, true);
    } catch {
      reportCopy(button, legacyCopy(text));
    }
  }

  if ("CommandEvent" in window) {
    document.addEventListener(
      "command",
      (event) => {
        if (event.command === "--copy") {
          runCopy(event.source, event.target);
        }
      },
      true
    );
  } else {
    document.addEventListener("click", (event) => {
      if (event.defaultPrevented) return;
      const button = event.target.closest('button[command="--copy"]');
      if (!button) return;
      const target = document.getElementById(button.getAttribute("commandfor"));
      if (target) runCopy(button, target);
    });
  }

  function createCopyControl(targetId, label) {
    const wrap = document.createElement("span");
    wrap.className = "copy";

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "copy-button";
    btn.setAttribute("command", "--copy");
    btn.setAttribute("commandfor", targetId);
    btn.setAttribute("aria-label", label);

    const copyIcon = document.createElement("span");
    copyIcon.className = "icon-copy";
    copyIcon.setAttribute("aria-hidden", "true");
    copyIcon.textContent = "Copy";

    const checkIcon = document.createElement("span");
    checkIcon.className = "icon-check";
    checkIcon.setAttribute("aria-hidden", "true");
    checkIcon.textContent = "✓";

    btn.append(copyIcon, checkIcon);

    const tip = document.createElement("span");
    tip.className = "tip";
    tip.setAttribute("role", "status");

    wrap.append(btn, tip);
    return wrap;
  }

  // Toast notifications (skip while modal dialog is open)
  function showToast(message, kind = "ok", ttl = 3200) {
    if (document.querySelector("dialog[open]")) return;
    els.toastRegion.querySelectorAll(".toast").forEach((el) => el.remove());
    const toast = document.createElement("div");
    toast.className = `toast ${kind}`;
    toast.setAttribute("popover", "manual");

    const textSpan = document.createElement("span");
    textSpan.textContent = message;

    const closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.className = "toast-close";
    closeBtn.setAttribute("aria-label", "Dismiss notification");
    closeBtn.textContent = "×";
    closeBtn.addEventListener("click", () => {
      toast.remove();
    });

    toast.append(textSpan, closeBtn);
    els.toastRegion.appendChild(toast);
    if (typeof toast.showPopover === "function") {
      try {
        toast.showPopover();
      } catch {
        // fallback renders in static container
      }
    }

    let announce = message;
    if (announce === state.lastToastMsg) announce += "\u00A0";
    state.lastToastMsg = announce;
    if (typeof els.liveAnnouncer.ariaNotify === "function") {
      els.liveAnnouncer.ariaNotify(announce);
    } else {
      els.liveAnnouncer.textContent = "";
      requestAnimationFrame(() => {
        els.liveAnnouncer.textContent = announce;
      });
    }

    setTimeout(() => {
      if (toast.contains(document.activeElement)) return;
      toast.remove();
    }, ttl);
  }

  function askConfirm(title, message, okLabel = "Clear") {
    return new Promise((resolve) => {
      els.confirmTitle.textContent = title;
      els.confirmMessage.textContent = message;
      els.confirmOkBtn.textContent = okLabel;
      const onClose = () => {
        const val = els.confirmDialog.returnValue;
        els.confirmDialog.returnValue = "";
        els.confirmDialog.removeEventListener("close", onClose);
        resolve(val === "confirm");
      };
      els.confirmDialog.addEventListener("close", onClose);
      els.confirmDialog.showModal();
    });
  }

  async function apiJson(url, opts = {}) {
    const headers = { ...(opts.headers || {}) };
    if (opts.body !== undefined && !("Content-Type" in headers)) {
      headers["Content-Type"] = "application/json";
    }
    const res = await fetch(url, { ...opts, headers });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.error || `HTTP ${res.status}`);
    }
    return data;
  }

  // Safe DOM-based Markdown renderer (zero innerHTML)
  function renderInline(text) {
    const frag = document.createDocumentFragment();
    const tokenRe = /(`[^`]+`|\*\*[^*]+\*\*|\*[^*\n]+\*|\[[^\]]+\]\(https?:\/\/[^)]+\))/g;
    let last = 0;
    let match;
    while ((match = tokenRe.exec(text)) !== null) {
      if (match.index > last) {
        frag.appendChild(document.createTextNode(text.slice(last, match.index)));
      }
      const tok = match[0];
      if (tok.startsWith("`") && tok.endsWith("`")) {
        const code = document.createElement("code");
        code.textContent = tok.slice(1, -1);
        frag.appendChild(code);
      } else if (tok.startsWith("**") && tok.endsWith("**")) {
        const strong = document.createElement("strong");
        strong.textContent = tok.slice(2, -2);
        frag.appendChild(strong);
      } else if (tok.startsWith("*") && tok.endsWith("*")) {
        const em = document.createElement("em");
        em.textContent = tok.slice(1, -1);
        frag.appendChild(em);
      } else if (tok.startsWith("[")) {
        const m = tok.match(/^\[([^\]]+)\]\((https?:\/\/[^)]+)\)$/);
        if (m) {
          const a = document.createElement("a");
          a.href = m[2];
          a.target = "_blank";
          a.rel = "noopener noreferrer";
          a.textContent = m[1];
          frag.appendChild(a);
        } else {
          frag.appendChild(document.createTextNode(tok));
        }
      }
      last = tokenRe.lastIndex;
    }
    if (last < text.length) {
      frag.appendChild(document.createTextNode(text.slice(last)));
    }
    return frag;
  }

  function renderMarkdown(text) {
    const frag = document.createDocumentFragment();
    const lines = String(text || "").split("\n");
    let i = 0;

    while (i < lines.length) {
      const line = lines[i];

      if (line.trim().startsWith("```")) {
        const codeLines = [];
        i += 1;
        while (i < lines.length && !lines[i].trim().startsWith("```")) {
          codeLines.push(lines[i]);
          i += 1;
        }
        const wrap = document.createElement("div");
        wrap.className = "copyable";
        const pre = document.createElement("pre");
        const code = document.createElement("code");
        const codeId = `code-${++state.copyUid}`;
        code.id = codeId;
        code.textContent = codeLines.join("\n");
        pre.appendChild(code);
        wrap.append(createCopyControl(codeId, "Copy code block"), pre);
        frag.appendChild(wrap);
        i += 1;
        continue;
      }

      if (/^#{1,3}\s+/.test(line)) {
        const level = line.match(/^(#{1,3})/)[1].length;
        const h = document.createElement(`h${level + 1}`);
        h.appendChild(renderInline(line.replace(/^#{1,3}\s+/, "")));
        frag.appendChild(h);
        i += 1;
        continue;
      }

      if (/^>\s?/.test(line)) {
        const bqLines = [];
        while (i < lines.length && /^>\s?/.test(lines[i])) {
          bqLines.push(lines[i].replace(/^>\s?/, ""));
          i += 1;
        }
        const bq = document.createElement("blockquote");
        bq.appendChild(renderInline(bqLines.join(" ")));
        frag.appendChild(bq);
        continue;
      }

      if (/^[-*]\s+/.test(line)) {
        const ul = document.createElement("ul");
        while (i < lines.length && /^[-*]\s+/.test(lines[i])) {
          const li = document.createElement("li");
          li.appendChild(renderInline(lines[i].replace(/^[-*]\s+/, "")));
          ul.appendChild(li);
          i += 1;
        }
        frag.appendChild(ul);
        continue;
      }

      if (/^\d+\.\s+/.test(line)) {
        const ol = document.createElement("ol");
        while (i < lines.length && /^\d+\.\s+/.test(lines[i])) {
          const li = document.createElement("li");
          li.appendChild(renderInline(lines[i].replace(/^\d+\.\s+/, "")));
          ol.appendChild(li);
          i += 1;
        }
        frag.appendChild(ol);
        continue;
      }

      if (line.trim() === "") {
        i += 1;
        continue;
      }

      const pLines = [];
      while (
        i < lines.length &&
        lines[i].trim() !== "" &&
        !lines[i].trim().startsWith("```") &&
        !/^#{1,3}\s+/.test(lines[i]) &&
        !/^[-*]\s+/.test(lines[i]) &&
        !/^\d+\.\s+/.test(lines[i]) &&
        !/^>\s?/.test(lines[i])
      ) {
        pLines.push(lines[i]);
        i += 1;
      }
      const p = document.createElement("p");
      p.appendChild(renderInline(pLines.join(" ")));
      frag.appendChild(p);
    }
    return frag;
  }

  function isNearBottom() {
    return els.messages.scrollHeight - els.messages.scrollTop - els.messages.clientHeight < 140;
  }

  function scrollToBottom(force = false) {
    if (!force && !isNearBottom()) return;
    if (state.scrollRaf) return;
    state.scrollRaf = requestAnimationFrame(() => {
      state.scrollRaf = 0;
      els.messages.scrollTop = els.messages.scrollHeight;
    });
  }

  function buildMessageEl(role, content, { isError = false, meta = null, deferred = false } = {}) {
    const card = document.createElement("article");
    card.className = `msg ${role}${isError ? " error" : ""}${deferred ? " deferred" : ""}`;

    const head = document.createElement("div");
    head.className = "msg-head";

    const roleEl = document.createElement("div");
    roleEl.className = "msg-role";
    roleEl.textContent = role === "user" ? "You" : isError ? "Error" : "LocalDesk AI";
    if (role === "assistant" && !isError && meta?.model) {
      const mSpan = document.createElement("span");
      mSpan.className = "msg-meta";
      mSpan.textContent = meta.model;
      roleEl.appendChild(mSpan);
    }
    head.appendChild(roleEl);

    const bodyEl = document.createElement("div");
    bodyEl.className = "msg-body";
    const bodyId = `msg-${++state.copyUid}`;
    bodyEl.id = bodyId;

    if (role === "user") {
      bodyEl.textContent = content;
    } else {
      bodyEl.appendChild(renderMarkdown(content));
      if (!isError && content) {
        const actions = document.createElement("div");
        actions.className = "msg-actions";
        const speakBtn = document.createElement("button");
        speakBtn.type = "button";
        speakBtn.className = "speak-btn";
        speakBtn.textContent = "Speak";
        speakBtn.setAttribute("aria-label", "Read reply aloud");
        speakBtn.addEventListener("click", () => {
          if (state.activeSpeakBtn === speakBtn) {
            stopSpeaking();
          } else {
            speakText(content, speakBtn);
          }
        });
        actions.append(speakBtn, createCopyControl(bodyId, "Copy reply"));
        head.appendChild(actions);
      }
    }

    card.append(head, bodyEl);
    return card;
  }

  function appendMessage(role, content, opts = {}) {
    if (els.emptyState) els.emptyState.hidden = true;
    const card = buildMessageEl(role, content, opts);
    els.messages.appendChild(card);
    scrollToBottom(true);
    return card;
  }

  function buildToolOutput(output) {
    const text = String(output || "");
    const lines = text.split("\n");
    if (lines.length > 6 || text.length > 420) {
      const details = document.createElement("details");
      details.className = "tool-details";
      const summary = document.createElement("summary");
      summary.textContent = `View output (${lines.length} lines)`;
      const out = document.createElement("pre");
      out.className = "tool-output";
      out.textContent = text;
      details.append(summary, out);
      return details;
    }
    const out = document.createElement("pre");
    out.className = "tool-output";
    out.textContent = text;
    return out;
  }

  function buildToolCard(name, args, statusText, { thinking = false, deferred = false } = {}) {
    const card = document.createElement("div");
    card.className = `tool-card${deferred ? " deferred" : ""}`;

    const head = document.createElement("div");
    head.className = "tool-card-head";

    const title = document.createElement("span");
    if (thinking) {
      const dot = document.createElement("span");
      dot.className = "thinking-dot";
      dot.setAttribute("aria-hidden", "true");
      title.appendChild(dot);
    }
    title.appendChild(document.createTextNode(thinking ? name : `Tool: ${name}`));

    const status = document.createElement("span");
    status.className = "tool-status";
    status.textContent = statusText;
    head.append(title, status);
    card.appendChild(head);

    if (args && Object.keys(args).length > 0) {
      const pre = document.createElement("pre");
      pre.className = "tool-args";
      pre.textContent = JSON.stringify(args, null, 2);
      card.appendChild(pre);
    }
    return { card, status };
  }

  function createToolCard(name, args, statusText, opts = {}) {
    if (els.emptyState) els.emptyState.hidden = true;
    const tc = buildToolCard(name, args, statusText, opts);
    els.messages.appendChild(tc.card);
    scrollToBottom();
    return tc;
  }

  function updateProviderBadge() {
    if (!state.config) return;
    const pid = state.config.active_provider;
    const p = state.config.providers?.[pid];
    if (!p) return;
    const isOffline = Boolean(p.offline);
    const missingKey = !isOffline && pid !== "custom" && !p.has_api_key;
    const prefix = isOffline ? "Offline" : missingKey ? "No Key" : "API";
    els.providerBadge.textContent = `${prefix} · ${p.model || p.label}`;
    els.providerBadge.classList.toggle("offline", isOffline);
    els.providerBadge.classList.toggle("missing-key", missingKey);
    if (els.emptyKeyHint) els.emptyKeyHint.hidden = !missingKey;
    if (els.autoSpeakToggle && state.config.tts) {
      els.autoSpeakToggle.checked = Boolean(state.config.tts.auto_speak);
    }
  }

  async function loadHealth() {
    try {
      const data = await apiJson("/api/health");
      const osName = data.os_name || "Desktop";
      els.emptyHeading.textContent = `Ready on your ${osName} Desktop`;
      const ramLine = (data.system_info || "")
        .split("\n")
        .find((l) => l.startsWith("RAM Total:"));
      const m = ramLine?.match(/RAM Total:\s*([\d.]+\s*GB),\s*Available:\s*([\d.]+\s*GB)/i);
      els.ramPill.textContent = m ? `RAM: ${m[1]} (${m[2]} free)` : ramLine || `${osName} Desktop Ready`;
      if (ramLine) els.ramPill.title = ramLine;
    } catch {
      els.ramPill.textContent = "Server Connected";
    }
  }

  async function loadConfig() {
    state.config = await apiJson("/api/config");
    updateProviderBadge();
  }

  async function loadConversations() {
    const data = await apiJson("/api/conversations");
    state.conversations = data.conversations || [];
    renderConversations();
  }

  function renderConversations() {
    const q = state.searchQuery.trim().toLowerCase();
    const list = q
      ? state.conversations.filter((c) => (c.title || "").toLowerCase().includes(q))
      : state.conversations;

    const frag = document.createDocumentFragment();
    if (list.length === 0) {
      const empty = document.createElement("div");
      empty.className = "conv-empty";
      empty.textContent = q ? "No matching chats." : "No chats yet.";
      frag.appendChild(empty);
      els.convList.replaceChildren(frag);
      return;
    }

    for (const c of list) {
      const row = document.createElement("div");
      row.className = `conv-item${c.id === state.currentConvId ? " active" : ""}`;
      row.setAttribute("role", "listitem");

      const titleBtn = document.createElement("button");
      titleBtn.type = "button";
      titleBtn.className = "conv-title-btn";
      titleBtn.textContent = c.title || "New Chat";
      titleBtn.addEventListener("click", () => {
        closeMobileSidebar();
        selectConversation(c.id);
      });

      const del = document.createElement("button");
      del.type = "button";
      del.className = "conv-del";
      del.title = "Delete chat";
      del.setAttribute("aria-label", `Delete chat ${c.title || "New Chat"}`);
      del.textContent = "×";
      del.addEventListener("click", async (e) => {
        e.stopPropagation();
        await apiJson(`/api/conversations/${encodeURIComponent(c.id)}`, { method: "DELETE" });
        if (state.currentConvId === c.id) {
          state.currentConvId = null;
          clearMessagesUI();
        }
        await loadConversations();
      });

      row.append(titleBtn, del);
      frag.appendChild(row);
    }
    els.convList.replaceChildren(frag);
  }

  function clearMessagesUI() {
    els.messages.replaceChildren();
    if (els.emptyState) {
      els.emptyState.hidden = false;
      els.messages.appendChild(els.emptyState);
    }
    els.chatTitle.textContent = "New Chat";
  }

  async function selectConversation(cid) {
    state.currentConvId = cid;
    renderConversations();
    try {
      const data = await apiJson(`/api/conversations/${encodeURIComponent(cid)}/messages`);
      els.chatTitle.textContent = data.conversation?.title || "Chat";
      const msgs = data.messages || [];
      if (msgs.length === 0) {
        clearMessagesUI();
        return;
      }
      const frag = document.createDocumentFragment();
      const deferThreshold = Math.max(0, msgs.length - 8);
      msgs.forEach((m, idx) => {
        const deferred = idx < deferThreshold;
        if (m.role === "user" || m.role === "assistant") {
          frag.appendChild(buildMessageEl(m.role, m.content, { meta: m.meta, deferred }));
        } else if (m.role === "tool") {
          const tc = buildToolCard(
            m.meta?.name || "tool",
            m.meta?.arguments || {},
            m.meta?.status || "completed",
            { deferred }
          );
          tc.card.appendChild(buildToolOutput(m.content));
          frag.appendChild(tc.card);
        }
      });
      els.messages.replaceChildren(frag);
      scrollToBottom(true);
    } catch (err) {
      showToast(`Failed to load chat: ${err.message}`, "err");
    }
  }

  async function createNewChat() {
    const conv = await apiJson("/api/conversations", {
      method: "POST",
      body: JSON.stringify({ title: "New Chat" }),
    });
    state.currentConvId = conv.id;
    clearMessagesUI();
    closeMobileSidebar();
    await loadConversations();
    els.promptInput.focus();
  }

  async function clearCurrentChat() {
    if (!state.currentConvId) {
      clearMessagesUI();
      return;
    }
    const ok = await askConfirm(
      "Clear This Chat?",
      "This removes all messages from the current conversation while keeping it open.",
      "Clear Chat"
    );
    if (!ok) return;
    try {
      await apiJson(`/api/conversations/${encodeURIComponent(state.currentConvId)}/messages`, {
        method: "DELETE",
      });
      clearMessagesUI();
      await loadConversations();
      showToast("Chat cleared.");
    } catch (err) {
      showToast(`Could not clear chat: ${err.message}`, "err");
    }
  }

  async function clearAllChats() {
    if (state.conversations.length === 0) return;
    const ok = await askConfirm(
      "Clear All Conversations?",
      `Permanently delete all ${state.conversations.length} saved chat(s)? Your API keys and settings will stay saved.`,
      "Delete All"
    );
    if (!ok) return;
    try {
      await apiJson("/api/conversations", { method: "DELETE" });
      state.currentConvId = null;
      clearMessagesUI();
      await loadConversations();
      showToast("All chats deleted.");
    } catch (err) {
      showToast(`Could not clear chats: ${err.message}`, "err");
    }
  }

  function setSendingUI(sending) {
    state.isSending = sending;
    els.sendBtn.disabled = sending;
    els.stopBtn.hidden = !sending;
  }

  async function sendChat(text) {
    if (state.isSending || !text.trim()) return;
    setSendingUI(true);
    state.abortCtrl = new AbortController();

    try {
      if (!state.currentConvId) {
        const conv = await apiJson("/api/conversations", {
          method: "POST",
          body: JSON.stringify({ title: "New Chat" }),
        });
        state.currentConvId = conv.id;
      }

      appendMessage("user", text);
      const thinkingCard = createToolCard("LocalDesk AI", {}, "Thinking...", { thinking: true });
      const toolCards = new Map();

      const res = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: state.abortCtrl.signal,
        body: JSON.stringify({
          conversation_id: state.currentConvId,
          message: text,
          enable_tools: els.toolsToggle.checked,
        }),
      });

      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(errData.error || `HTTP ${res.status}`);
      }

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });

        let sep;
        while ((sep = buffer.indexOf("\n\n")) !== -1) {
          const rawEvent = buffer.slice(0, sep);
          buffer = buffer.slice(sep + 2);
          let evType = "message";
          let evData = "{}";
          for (const line of rawEvent.split("\n")) {
            if (line.startsWith("event:")) evType = line.slice(6).trim();
            if (line.startsWith("data:")) evData = line.slice(5).trim();
          }
          let payload = {};
          try {
            payload = JSON.parse(evData);
          } catch {
            continue;
          }

          if (evType === "thinking") {
            thinkingCard.status.textContent = `Thinking (${payload.model || payload.provider})...`;
          } else if (evType === "title_updated") {
            els.chatTitle.textContent = payload.title || "Chat";
            loadConversations();
          } else if (evType === "tasks_updated") {
            loadTasks();
          } else if (evType === "tool_start") {
            const tc = createToolCard(payload.name, payload.arguments, "Running...");
            toolCards.set(payload.tool_id, tc);
          } else if (evType === "approval_required") {
            const tc = createToolCard(payload.name, payload.arguments, "Waiting for approval");
            const actions = document.createElement("div");
            actions.className = "approval-actions";
            const approveBtn = document.createElement("button");
            approveBtn.type = "button";
            approveBtn.className = "btn btn-primary btn-sm";
            approveBtn.textContent = "Approve & Run";
            const denyBtn = document.createElement("button");
            denyBtn.type = "button";
            denyBtn.className = "btn btn-danger-ghost btn-sm";
            denyBtn.textContent = "Deny";

            const decide = async (approved) => {
              approveBtn.disabled = true;
              denyBtn.disabled = true;
              tc.status.textContent = approved ? "Running..." : "Denied";
              await apiJson("/api/approve", {
                method: "POST",
                body: JSON.stringify({ approval_id: payload.approval_id, approved }),
              });
            };
            approveBtn.addEventListener("click", () => decide(true));
            denyBtn.addEventListener("click", () => decide(false));
            actions.append(approveBtn, denyBtn);
            tc.card.appendChild(actions);
            toolCards.set(payload.tool_id, tc);
            scrollToBottom(true);
          } else if (evType === "tool_result") {
            const tc =
              toolCards.get(payload.tool_id) ||
              createToolCard(payload.name, payload.arguments, payload.status);
            tc.status.textContent = payload.status === "completed" ? "Completed" : "Denied";
            tc.card.appendChild(buildToolOutput(payload.output || ""));
            scrollToBottom();
          } else if (evType === "assistant_message") {
            thinkingCard.card.remove();
            const replyText = payload.content || "";
            const card = appendMessage("assistant", replyText, {
              meta: { model: state.config?.providers?.[state.config.active_provider]?.model || "" },
            });
            if (els.autoSpeakToggle?.checked && replyText) {
              speakText(replyText, card.querySelector(".speak-btn"));
            }
          } else if (evType === "error") {
            thinkingCard.card.remove();
            appendMessage("assistant", payload.message || "Unknown error", { isError: true });
          } else if (evType === "done") {
            if (thinkingCard.card.isConnected) thinkingCard.card.remove();
          }
        }
      }
      if (thinkingCard.card.isConnected) thinkingCard.card.remove();
    } catch (err) {
      document.querySelectorAll(".thinking-dot").forEach((d) => d.closest(".tool-card")?.remove());
      if (err.name === "AbortError") {
        appendMessage("assistant", "Stopped.", { isError: false });
      } else {
        appendMessage("assistant", `Request failed: ${err.message}`, { isError: true });
      }
    } finally {
      state.abortCtrl = null;
      setSendingUI(false);
      await loadConversations();
    }
  }

  // Text-to-Speech (TTS) playback helpers
  function stripMarkdownForSpeech(text) {
    return String(text || "")
      .replace(/```[\s\S]*?```/g, " Code block omitted. ")
      .replace(/\[([^\]]+)\]\((?:https?:\/\/|mailto:)[^)]+\)/g, "$1")
      .replace(/https?:\/\/\S+/g, " link ")
      .replace(/`([^`]+)`/g, "$1")
      .replace(/\*\*([^*]+)\*\*/g, "$1")
      .replace(/\*([^*\n]+)\*/g, "$1")
      .replace(/^\s{0,3}#{1,6}\s+/gm, "")
      .replace(/^\s*>\s?/gm, "")
      .replace(/^\s*[-*]\s+/gm, "")
      .replace(/\s+/g, " ")
      .trim()
      .slice(0, 4000);
  }

  function stopSpeaking() {
    if (state.activeAudio) {
      try {
        state.activeAudio.pause();
        state.activeAudio.currentTime = 0;
      } catch {
        // ignore
      }
      state.activeAudio = null;
    }
    if (state.activeAudioUrl) {
      URL.revokeObjectURL(state.activeAudioUrl);
      state.activeAudioUrl = null;
    }
    if ("speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
    if (state.activeSpeakBtn) {
      state.activeSpeakBtn.textContent = "Speak";
      state.activeSpeakBtn.classList.remove("speaking");
      state.activeSpeakBtn = null;
    }
  }

  function speakWithBrowser(text, voiceName, speed, btn) {
    if (!("speechSynthesis" in window)) {
      showToast("Browser speech synthesis is not supported.", "err");
      return;
    }
    const clean = stripMarkdownForSpeech(text);
    if (!clean) return;
    const utter = new SpeechSynthesisUtterance(clean);
    utter.rate = Math.max(0.5, Math.min(2.0, Number(speed) || 1.0));
    if (voiceName) {
      const voices = window.speechSynthesis.getVoices();
      const match = voices.find((v) => v.name === voiceName);
      if (match) utter.voice = match;
    }
    if (btn) {
      btn.textContent = "Stop";
      btn.classList.add("speaking");
      state.activeSpeakBtn = btn;
    }
    utter.onend = () => {
      if (state.activeSpeakBtn === btn) stopSpeaking();
    };
    utter.onerror = () => {
      if (state.activeSpeakBtn === btn) stopSpeaking();
    };
    window.speechSynthesis.speak(utter);
  }

  async function playAudioBlob(blob, btn) {
    const url = URL.createObjectURL(blob);
    const audio = new Audio(url);
    state.activeAudio = audio;
    state.activeAudioUrl = url;
    if (btn) {
      btn.textContent = "Stop";
      btn.classList.add("speaking");
      state.activeSpeakBtn = btn;
    }
    const cleanup = () => {
      if (state.activeAudioUrl === url) {
        URL.revokeObjectURL(url);
        state.activeAudioUrl = null;
      }
      if (state.activeAudio === audio) stopSpeaking();
    };
    audio.onended = cleanup;
    audio.onerror = cleanup;
    try {
      await audio.play();
    } catch (err) {
      cleanup();
      throw err;
    }
  }

  async function speakText(text, btn = null) {
    stopSpeaking();
    const tts = state.config?.tts || { engine: "browser", speed: 1.0, voice: "" };
    if (tts.engine === "browser") {
      speakWithBrowser(text, tts.voice, tts.speed, btn);
      return;
    }
    if (btn) {
      btn.textContent = "Loading…";
      btn.classList.add("speaking");
      state.activeSpeakBtn = btn;
    }
    try {
      const res = await fetch("/api/tts/speak", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text, voice: tts.voice || "", speed: tts.speed || 1.0 }),
      });
      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(errData.error || `HTTP ${res.status}`);
      }
      const blob = await res.blob();
      await playAudioBlob(blob, btn);
    } catch (err) {
      stopSpeaking();
      showToast(`TTS error: ${err.message}`, "err");
    }
  }

  // Speech-to-Text (STT) recording, 16 kHz mono WAV encoding & settings helpers
  function announceLive(message) {
    if (!els.liveAnnouncer) return;
    els.liveAnnouncer.textContent = "";
    requestAnimationFrame(() => {
      els.liveAnnouncer.textContent = message;
    });
  }

  function formatDuration(ms) {
    const totalSec = Math.max(0, Math.floor(ms / 1000));
    const mins = Math.floor(totalSec / 60);
    const secs = String(totalSec % 60).padStart(2, "0");
    return `${mins}:${secs}`;
  }

  function stopRecordTimer() {
    if (state.recordTimerId) {
      clearInterval(state.recordTimerId);
      state.recordTimerId = 0;
    }
    if (els.micTimer) {
      els.micTimer.hidden = true;
      els.micTimer.textContent = "0:00";
    }
  }

  function startRecordTimer() {
    stopRecordTimer();
    state.recordStartMs = Date.now();
    if (els.micTimer) {
      els.micTimer.hidden = false;
      els.micTimer.textContent = "0:00";
    }
    state.recordTimerId = setInterval(() => {
      if (els.micTimer) {
        els.micTimer.textContent = formatDuration(Date.now() - state.recordStartMs);
      }
    }, 500);
  }

  function setMicUI(mode) {
    if (!els.micBtn) return;
    els.micBtn.classList.toggle("recording", mode === "recording");
    els.micBtn.classList.toggle("transcribing", mode === "transcribing");
    els.micBtn.setAttribute("aria-pressed", String(mode === "recording"));
    els.micBtn.disabled = mode === "transcribing";
    if (mode === "recording") {
      els.micBtn.setAttribute("aria-label", "Stop recording");
      els.micBtn.title = "Stop listening and transcribe (Alt+M)";
    } else if (mode === "transcribing") {
      els.micBtn.setAttribute("aria-label", "Transcribing audio");
      els.micBtn.title = "Transcribing audio...";
    } else {
      els.micBtn.setAttribute("aria-label", "Start voice input");
      els.micBtn.title = "Speak message (Alt+M)";
    }
  }

  function stopMicTracks() {
    if (state.mediaStream) {
      state.mediaStream.getTracks().forEach((t) => t.stop());
      state.mediaStream = null;
    }
  }

  function resizePromptInput() {
    if (state.resizeRaf) return;
    state.resizeRaf = requestAnimationFrame(() => {
      state.resizeRaf = 0;
      els.promptInput.style.height = "auto";
      els.promptInput.style.height = `${Math.min(180, els.promptInput.scrollHeight)}px`;
    });
  }

  function applyTranscript(text, { interim = false, baseText = "", isFinal = false } = {}) {
    const clean = String(text || "").trim();
    if (!clean) return;
    const prefix = baseText.trim();
    els.promptInput.value = prefix ? `${prefix} ${clean}` : clean;
    resizePromptInput();
    if (!interim && isFinal) {
      els.promptInput.focus();
      if (state.config?.stt?.auto_send && !state.isSending && els.promptInput.value.trim()) {
        els.chatForm.requestSubmit();
      }
    }
  }

  function encodeFloat32ToWav16(samples, sampleRate) {
    const buf = new ArrayBuffer(44 + samples.length * 2);
    const view = new DataView(buf);
    const writeStr = (offset, str) => {
      for (let i = 0; i < str.length; i++) view.setUint8(offset + i, str.charCodeAt(i));
    };
    writeStr(0, "RIFF");
    view.setUint32(4, 36 + samples.length * 2, true);
    writeStr(8, "WAVE");
    writeStr(12, "fmt ");
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true); // PCM
    view.setUint16(22, 1, true); // mono
    view.setUint32(24, sampleRate, true);
    view.setUint32(28, sampleRate * 2, true); // byte rate
    view.setUint16(32, 2, true); // block align
    view.setUint16(34, 16, true); // bits per sample
    writeStr(36, "data");
    view.setUint32(40, samples.length * 2, true);
    let offset = 44;
    for (let i = 0; i < samples.length; i++, offset += 2) {
      const s = Math.max(-1, Math.min(1, samples[i]));
      view.setInt16(offset, s < 0 ? s * 0x8000 : s * 0x7fff, true);
    }
    return new Blob([buf], { type: "audio/wav" });
  }

  async function convertBlobToWav16k(blob) {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) {
      return { blob, mimeType: blob.type || "audio/webm", filename: "recording.webm" };
    }
    const ctx = new AudioCtx();
    try {
      const arrBuf = await blob.arrayBuffer();
      const decoded = await ctx.decodeAudioData(arrBuf);
      const targetRate = 16000;
      const frameCount = Math.max(1, Math.ceil(decoded.duration * targetRate));
      const offline = new OfflineAudioContext(1, frameCount, targetRate);
      const src = offline.createBufferSource();
      src.buffer = decoded;
      src.connect(offline.destination);
      src.start(0);
      const rendered = await offline.startRendering();
      const wavBlob = encodeFloat32ToWav16(rendered.getChannelData(0), targetRate);
      return { blob: wavBlob, mimeType: "audio/wav", filename: "recording.wav" };
    } catch {
      const rawMime = (blob.type || "audio/webm").split(";")[0].trim();
      const ext = rawMime.includes("ogg") ? ".ogg" : rawMime.includes("mp4") ? ".mp4" : ".webm";
      return { blob, mimeType: rawMime, filename: `recording${ext}` };
    } finally {
      try {
        await ctx.close();
      } catch {
        // ignore
      }
    }
  }

  function blobToBase64(blob) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => {
        const res = String(reader.result || "");
        const idx = res.indexOf(",");
        resolve(idx >= 0 ? res.slice(idx + 1) : res);
      };
      reader.onerror = () => reject(new Error("Could not read recorded audio."));
      reader.readAsDataURL(blob);
    });
  }

  function startBrowserDictation() {
    const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRec) {
      showToast(
        "Browser voice input is not supported here. Switch STT Engine to Whisper HTTP (Offline) or Gemini 3.5 Transcribe in Settings.",
        "err",
        5200
      );
      return;
    }
    const rec = new SpeechRec();
    const langCfg = (state.config?.stt?.language || "en").trim();
    rec.lang = !langCfg || langCfg.toLowerCase() === "auto" ? "en-US" : langCfg;
    rec.interimResults = true;
    rec.continuous = true;

    let finalText = "";
    state.dictationBaseText = els.promptInput.value;
    state.recognition = rec;
    state.isRecording = true;
    setMicUI("recording");
    startRecordTimer();
    announceLive("Listening for voice input.");

    rec.onresult = (event) => {
      let interimText = "";
      for (let i = event.resultIndex; i < event.results.length; i++) {
        const chunk = event.results[i][0]?.transcript || "";
        if (event.results[i].isFinal) {
          finalText += (finalText ? " " : "") + chunk.trim();
        } else {
          interimText += chunk;
        }
      }
      const combined = [finalText, interimText.trim()].filter(Boolean).join(" ");
      applyTranscript(combined, { interim: true, baseText: state.dictationBaseText });
    };

    rec.onerror = (event) => {
      if (event.error === "aborted" || event.error === "no-speech") return;
      const msgMap = {
        "not-allowed": "Microphone permission denied. Allow mic access in browser settings.",
        "audio-capture": "No microphone found on this PC.",
        network: "Browser speech service failed (network error). Try offline Whisper STT in Settings.",
      };
      showToast(msgMap[event.error] || `Voice input error: ${event.error}`, "err", 4800);
    };

    rec.onend = () => {
      const wasRecording = state.isRecording;
      state.isRecording = false;
      state.recognition = null;
      stopRecordTimer();
      setMicUI("idle");
      if (wasRecording && finalText.trim()) {
        applyTranscript(finalText.trim(), { baseText: state.dictationBaseText, isFinal: true });
        announceLive("Voice input ready.");
      }
    };

    try {
      rec.start();
    } catch (err) {
      state.isRecording = false;
      state.recognition = null;
      stopRecordTimer();
      setMicUI("idle");
      showToast(`Could not start microphone: ${err.message}`, "err");
    }
  }

  async function startMediaRecording() {
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      showToast("Microphone recording is unavailable in this browser context.", "err");
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      state.mediaStream = stream;
      state.recordChunks = [];
      state.dictationBaseText = els.promptInput.value;

      const mimeCandidates = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/mp4"];
      const preferredMime = mimeCandidates.find((m) => MediaRecorder.isTypeSupported?.(m)) || "";
      const recorder = preferredMime ? new MediaRecorder(stream, { mimeType: preferredMime }) : new MediaRecorder(stream);
      state.mediaRecorder = recorder;

      recorder.ondataavailable = (ev) => {
        if (ev.data && ev.data.size > 0) state.recordChunks.push(ev.data);
      };

      recorder.onstop = async () => {
        stopMicTracks();
        stopRecordTimer();
        state.isRecording = false;
        state.mediaRecorder = null;
        const rawBlob = new Blob(state.recordChunks, { type: recorder.mimeType || "audio/webm" });
        state.recordChunks = [];
        if (rawBlob.size < 200) {
          setMicUI("idle");
          showToast("Recording was too short. Try again.", "err");
          return;
        }
        state.isTranscribing = true;
        setMicUI("transcribing");
        announceLive("Transcribing audio...");
        try {
          const converted = await convertBlobToWav16k(rawBlob);
          const audioBase64 = await blobToBase64(converted.blob);
          const res = await apiJson("/api/stt/transcribe", {
            method: "POST",
            body: JSON.stringify({
              audio_base64: audioBase64,
              mime_type: converted.mimeType,
              filename: converted.filename,
              language: state.config?.stt?.language || "en",
            }),
          });
          const text = String(res.text || "").trim();
          if (!text) {
            showToast("No speech detected in that clip.", "err");
            announceLive("No speech detected.");
          } else {
            applyTranscript(text, { baseText: state.dictationBaseText, isFinal: true });
            announceLive("Transcription added to message box.");
          }
        } catch (err) {
          showToast(`STT error: ${err.message}`, "err", 5200);
          announceLive(`Speech transcription failed: ${err.message}`);
        } finally {
          state.isTranscribing = false;
          setMicUI("idle");
        }
      };

      recorder.start();
      state.isRecording = true;
      setMicUI("recording");
      startRecordTimer();
      announceLive("Recording started. Click again to stop and transcribe.");
    } catch (err) {
      stopMicTracks();
      stopRecordTimer();
      setMicUI("idle");
      const msg =
        err.name === "NotAllowedError"
          ? "Microphone permission denied. Allow mic access in your browser."
          : err.name === "NotFoundError"
            ? "No microphone detected on this PC."
            : `Microphone error: ${err.message}`;
      showToast(msg, "err", 4800);
    }
  }

  function stopVoiceInput() {
    if (state.recognition) {
      try {
        state.recognition.stop();
      } catch {
        // ignore
      }
      return;
    }
    if (state.mediaRecorder && state.mediaRecorder.state !== "inactive") {
      try {
        state.mediaRecorder.stop();
      } catch {
        stopMicTracks();
        stopRecordTimer();
        state.isRecording = false;
        setMicUI("idle");
      }
    }
  }

  function toggleVoiceInput() {
    if (state.isTranscribing) return;
    if (state.isRecording) {
      stopVoiceInput();
      return;
    }
    const engine = state.config?.stt?.engine || "browser";
    if (engine === "browser") {
      startBrowserDictation();
    } else {
      startMediaRecording();
    }
  }

  // Persistent Tasks panel helpers
  const ACTIVE_TASK_STATUSES = new Set(["waiting_approval", "in_progress", "blocked", "pending", "partial"]);
  const DONE_TASK_STATUSES = new Set(["completed", "failed", "cancelled"]);

  function appendTaskListSection(container, label, items, isErr = false) {
    if (!Array.isArray(items) || items.length === 0) return;
    const sec = document.createElement("div");
    sec.className = "task-detail-section";
    const strong = document.createElement("strong");
    strong.textContent = label;
    const ul = document.createElement("ul");
    ul.className = `task-detail-list${isErr ? " task-detail-err" : ""}`;
    for (const item of items) {
      const li = document.createElement("li");
      li.textContent = item;
      ul.appendChild(li);
    }
    sec.append(strong, ul);
    container.appendChild(sec);
  }

  function renderTasks() {
    const activeCount = state.tasks.filter((t) => ACTIVE_TASK_STATUSES.has(t.status)).length;
    els.tasksCountBadge.textContent = String(activeCount);
    els.tasksCountBadge.hidden = activeCount === 0;

    let filtered = state.tasks;
    if (state.tasksFilter === "active") {
      filtered = state.tasks.filter((t) => ACTIVE_TASK_STATUSES.has(t.status));
    } else if (state.tasksFilter === "done") {
      filtered = state.tasks.filter((t) => DONE_TASK_STATUSES.has(t.status));
    }

    const frag = document.createDocumentFragment();
    if (filtered.length === 0) {
      const empty = document.createElement("div");
      empty.className = "tasks-empty";
      empty.textContent =
        state.tasksFilter === "active"
          ? "No active tasks. Multi-step tasks tracked by the AI appear here and survive restarts."
          : state.tasksFilter === "done"
            ? "No finished tasks."
            : "No persistent tasks saved yet.";
      frag.appendChild(empty);
      els.tasksList.replaceChildren(frag);
      return;
    }

    for (const t of filtered) {
      const details = document.createElement("details");
      details.className = "task-item";

      const summary = document.createElement("summary");
      const badge = document.createElement("span");
      badge.className = `task-status-pill ${t.status}`;
      badge.textContent = t.status.replaceAll("_", " ");

      const obj = document.createElement("span");
      obj.className = "task-obj";
      obj.textContent = t.objective;
      obj.title = `${t.id}: ${t.objective}`;

      const totalSteps = (t.completed_steps?.length || 0) + (t.pending_steps?.length || 0);
      const metaParts = [t.id];
      if (totalSteps > 0) metaParts.push(`${t.completed_steps.length}/${totalSteps} steps`);
      if (t.retries > 0) metaParts.push(`${t.retries} retr${t.retries === 1 ? "y" : "ies"}`);
      const meta = document.createElement("span");
      meta.className = "task-meta";
      meta.textContent = metaParts.join(" · ");

      summary.append(badge, obj, meta);
      details.appendChild(summary);

      const body = document.createElement("div");
      body.className = "task-detail-body";
      appendTaskListSection(body, "Plan", t.plan);
      appendTaskListSection(body, "Completed Steps", t.completed_steps);
      appendTaskListSection(body, "Pending Steps", t.pending_steps);
      appendTaskListSection(body, "Required Approvals", t.required_approvals);
      appendTaskListSection(body, "Errors", t.errors, true);
      if (t.final_result) {
        const resSec = document.createElement("div");
        resSec.className = "task-detail-section";
        const strong = document.createElement("strong");
        strong.textContent = "Final Result";
        const p = document.createElement("div");
        p.textContent = t.final_result;
        resSec.append(strong, p);
        body.appendChild(resSec);
      }

      const actions = document.createElement("div");
      actions.className = "task-actions";
      if (!DONE_TASK_STATUSES.has(t.status)) {
        const doneBtn = document.createElement("button");
        doneBtn.type = "button";
        doneBtn.className = "btn btn-ghost btn-sm";
        doneBtn.textContent = "Mark Done";
        doneBtn.addEventListener("click", async () => {
          await apiJson(`/api/tasks/${encodeURIComponent(t.id)}`, {
            method: "POST",
            body: JSON.stringify({ status: "completed" }),
          });
          loadTasks();
        });
        actions.appendChild(doneBtn);
      }
      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn btn-danger-ghost btn-sm";
      delBtn.textContent = "Delete";
      delBtn.addEventListener("click", async () => {
        await apiJson(`/api/tasks/${encodeURIComponent(t.id)}`, { method: "DELETE" });
        loadTasks();
      });
      actions.appendChild(delBtn);
      body.appendChild(actions);

      details.appendChild(body);
      frag.appendChild(details);
    }
    els.tasksList.replaceChildren(frag);
  }

  async function loadTasks() {
    try {
      const data = await apiJson("/api/tasks");
      state.tasks = data.tasks || [];
      renderTasks();
    } catch {
      // Keep UI calm if offline/restarting
    }
  }

  function setTasksPanelOpen(open) {
    els.tasksPanel.hidden = !open;
    els.tasksToggleBtn.setAttribute("aria-expanded", String(open));
    if (open) loadTasks();
  }

  function closeMobileSidebar() {
    els.shell.classList.remove("mobile-sidebar-open");
    els.mobileBackdrop.hidden = true;
  }

  // Event Wiring
  els.autoSpeakToggle.addEventListener("change", async () => {
    const prev = !els.autoSpeakToggle.checked;
    try {
      state.config = await apiJson("/api/config", {
        method: "POST",
        body: JSON.stringify({ tts: { auto_speak: els.autoSpeakToggle.checked } }),
      });
      showToast(els.autoSpeakToggle.checked ? "Auto-Speak enabled." : "Auto-Speak turned off.");
    } catch (err) {
      els.autoSpeakToggle.checked = prev;
      showToast(`Could not save Voice toggle: ${err.message}`, "err");
    }
  });

  els.micBtn.addEventListener("click", toggleVoiceInput);

  els.tasksToggleBtn.addEventListener("click", () => {
    setTasksPanelOpen(els.tasksPanel.hidden);
  });
  els.closeTasksBtn.addEventListener("click", () => setTasksPanelOpen(false));
  els.clearDoneTasksBtn.addEventListener("click", async () => {
    await apiJson("/api/tasks", { method: "DELETE" });
    loadTasks();
    showToast("Cleared finished tasks.");
  });
  for (const btn of document.querySelectorAll(".tasks-filter-btn")) {
    btn.addEventListener("click", () => {
      state.tasksFilter = btn.dataset.filter || "active";
      for (const b of document.querySelectorAll(".tasks-filter-btn")) {
        b.classList.toggle("active", b === btn);
      }
      renderTasks();
    });
  }

  els.newChatBtn.addEventListener("click", createNewChat);
  els.clearChatBtn.addEventListener("click", clearCurrentChat);
  els.clearAllBtn.addEventListener("click", clearAllChats);

  els.toggleSidebarBtn.addEventListener("click", () => {
    if (window.innerWidth <= 768) {
      const open = els.shell.classList.toggle("mobile-sidebar-open");
      els.mobileBackdrop.hidden = !open;
      els.toggleSidebarBtn.setAttribute("aria-expanded", String(open));
    } else {
      const collapsed = els.shell.classList.toggle("sidebar-collapsed");
      els.toggleSidebarBtn.setAttribute("aria-expanded", String(!collapsed));
    }
  });

  els.mobileBackdrop.addEventListener("click", closeMobileSidebar);

  els.chatSearch.addEventListener("input", () => {
    clearTimeout(state.searchTimer);
    state.searchTimer = setTimeout(() => {
      state.searchQuery = els.chatSearch.value;
      renderConversations();
    }, 120);
  });

  els.stopBtn.addEventListener("click", () => {
    state.abortCtrl?.abort();
  });

  els.chatForm.addEventListener("submit", (e) => {
    e.preventDefault();
    if (state.isRecording) stopVoiceInput();
    const text = els.promptInput.value.trim();
    if (!text) return;
    els.promptInput.value = "";
    els.promptInput.style.height = "auto";
    sendChat(text);
  });

  els.promptInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      els.chatForm.requestSubmit();
    }
  });

  // Coalesced textarea auto-resize (prevents layout thrashing)
  els.promptInput.addEventListener("input", resizePromptInput);

  document.addEventListener("keydown", (e) => {
    if (e.repeat || e.ctrlKey || e.metaKey || document.querySelector("dialog[open]")) return;
    if (e.altKey && e.key.toLowerCase() === "n") {
      e.preventDefault();
      createNewChat();
    } else if (e.altKey && e.key.toLowerCase() === "m") {
      e.preventDefault();
      toggleVoiceInput();
    }
  });

  for (const btn of document.querySelectorAll(".quick-btn")) {
    btn.addEventListener("click", () => sendChat(btn.dataset.prompt || ""));
  }

  window.addEventListener("pageshow", (ev) => {
    if (ev.persisted) loadConfig();
  });
  window.addEventListener("pagehide", stopSpeaking);

  // Parallel initial load
  Promise.all([loadConfig(), loadConversations(), loadTasks(), loadHealth()]);
})();
