(() => {
  "use strict";

  const MODEL_SUGGESTIONS = {
    ollama: ["qwen2.5:3b", "llama3.2:3b", "qwen2.5-coder:7b", "gemma3:4b", "phi4-mini"],
    llamacpp: ["local-model"],
    openai: ["gpt-4o-mini", "gpt-4.1-mini", "gpt-4o"],
    anthropic: ["claude-3-5-haiku-latest", "claude-sonnet-4-0"],
    gemini: ["gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.5-flash-lite"],
    openrouter: ["openai/gpt-4o-mini", "google/gemini-2.5-flash", "anthropic/claude-3.5-haiku"],
    custom: [],
  };

  const state = {
    config: null,
    conversations: [],
    currentConvId: null,
    isSending: false,
    abortCtrl: null,
    searchQuery: "",
    draftProviders: {},
    revealedKeyFor: null,
    copyUid: 0,
    lastToastMsg: "",
    lastCopyMsg: "",
    scrollRaf: 0,
    resizeRaf: 0,
    searchTimer: 0,
    activeAudio: null,
    activeSpeakBtn: null,
    ttsStatus: null,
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
    promptInput: $("prompt-input"),
    sendBtn: $("send-btn"),
    stopBtn: $("stop-btn"),
    newChatBtn: $("new-chat-btn"),
    toggleSidebarBtn: $("toggle-sidebar-btn"),
    openSettingsBtn: $("open-settings-btn"),
    settingsDialog: $("settings-dialog"),
    closeSettingsBtn: $("close-settings-btn"),
    cancelSettingsBtn: $("cancel-settings-btn"),
    settingsForm: $("settings-form"),
    activeProvider: $("active-provider"),
    executionMode: $("execution-mode"),
    workspaceDir: $("workspace-dir"),
    providerEditorTitle: $("provider-editor-title"),
    providerModePill: $("provider-mode-pill"),
    providerBaseUrl: $("provider-base-url"),
    providerModel: $("provider-model"),
    modelSuggestions: $("model-suggestions"),
    providerApiKey: $("provider-api-key"),
    apiKeyStatus: $("api-key-status"),
    apiKeyHint: $("api-key-hint"),
    apiKeyField: $("api-key-field"),
    toggleKeyVisBtn: $("toggle-key-visibility-btn"),
    clearKeyBtn: $("clear-key-btn"),
    testConnBtn: $("test-conn-btn"),
    testConnStatus: $("test-conn-status"),
    ollamaBox: $("ollama-models-box"),
    ollamaList: $("ollama-models-list"),
    refreshOllamaBtn: $("refresh-ollama-btn"),
    ttsStatusPill: $("tts-status-pill"),
    ttsEngine: $("tts-engine"),
    ttsSpeed: $("tts-speed"),
    ttsSpeedVal: $("tts-speed-val"),
    ttsVoice: $("tts-voice"),
    ttsVoiceSuggestions: $("tts-voice-suggestions"),
    ttsBaseUrlField: $("tts-base-url-field"),
    ttsBaseUrl: $("tts-base-url"),
    ttsModelField: $("tts-model-field"),
    ttsModel: $("tts-model"),
    ttsApiKeyField: $("tts-api-key-field"),
    ttsApiKey: $("tts-api-key"),
    ttsApiKeyStatus: $("tts-api-key-status"),
    detectTtsBtn: $("detect-tts-btn"),
    testTtsBtn: $("test-tts-btn"),
    testTtsStatus: $("test-tts-status"),
    ttsHint: $("tts-hint"),
    settingTemp: $("setting-temperature"),
    settingMaxTokens: $("setting-max-tokens"),
    settingMaxSteps: $("setting-max-steps"),
    settingSysPrompt: $("setting-system-prompt"),
    configPathHint: $("config-path-hint"),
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

  // Settings Modal (preserves saved API keys & per-provider unsaved drafts)
  function captureCurrentDraft(pid) {
    if (!pid || !state.config?.providers?.[pid]) return;
    const prev = state.draftProviders[pid] || {};
    const draft = {
      base_url: els.providerBaseUrl.value.trim(),
      model: els.providerModel.value.trim(),
    };
    const typedKey = els.providerApiKey.value.trim();
    if (typedKey && state.revealedKeyFor !== pid) {
      draft.api_key = typedKey;
    } else if (state.revealedKeyFor === pid && typedKey) {
      draft.api_key = typedKey;
    } else if (prev.api_key) {
      draft.api_key = prev.api_key;
    }
    state.draftProviders[pid] = draft;
  }

  function renderProviderOptions() {
    els.activeProvider.replaceChildren();
    for (const [pid, p] of Object.entries(state.config.providers)) {
      const opt = document.createElement("option");
      opt.value = pid;
      const tags = [];
      if (p.offline) tags.push("Offline");
      else if (p.has_api_key) tags.push("Key saved");
      opt.textContent = `${p.label || pid}${tags.length ? ` (${tags.join(", ")})` : ""}`;
      els.activeProvider.appendChild(opt);
    }
  }

  function populateProviderEditor(pid) {
    const p = state.config.providers[pid];
    if (!p) return;
    const draft = state.draftProviders[pid] || {};
    state.revealedKeyFor = null;

    els.providerEditorTitle.textContent = p.label || pid;
    els.providerModePill.textContent = p.offline ? "Offline Local" : "Cloud API";
    els.providerBaseUrl.value = draft.base_url ?? p.base_url ?? "";
    els.providerModel.value = draft.model ?? p.model ?? "";

    // Model suggestions datalist
    els.modelSuggestions.replaceChildren();
    for (const m of MODEL_SUGGESTIONS[pid] || []) {
      const opt = document.createElement("option");
      opt.value = m;
      els.modelSuggestions.appendChild(opt);
    }

    // API key status & draft handling
    const isOllama = pid === "ollama";
    els.apiKeyField.hidden = isOllama;
    els.providerApiKey.type = "password";
    els.toggleKeyVisBtn.textContent = "Show";
    els.providerApiKey.value = draft.api_key || "";

    if (p.has_api_key) {
      els.apiKeyStatus.textContent = `Saved (${p.api_key_masked})`;
      els.apiKeyStatus.className = "key-status-pill saved";
      els.providerApiKey.placeholder = `Saved: ${p.api_key_masked} (leave blank to keep, or paste to replace)`;
      els.apiKeyHint.textContent = "Your key is securely saved on disk. Leave the box blank to keep using it, or click Show to view it.";
      els.clearKeyBtn.hidden = false;
      els.toggleKeyVisBtn.hidden = false;
    } else {
      els.apiKeyStatus.textContent = draft.api_key ? "Unsaved key entered" : "Not set";
      els.apiKeyStatus.className = "key-status-pill";
      els.providerApiKey.placeholder = "Paste API key here";
      els.apiKeyHint.textContent = "Keys are saved locally in config.json and persist across refreshes.";
      els.clearKeyBtn.hidden = true;
      els.toggleKeyVisBtn.hidden = !draft.api_key;
    }

    els.testConnStatus.textContent = "";
    els.testConnStatus.className = "test-status";

    els.ollamaBox.hidden = !isOllama;
    if (isOllama) refreshOllamaModels();
  }

  async function refreshOllamaModels() {
    els.ollamaList.textContent = "Checking local Ollama...";
    try {
      const data = await apiJson("/api/ollama/models");
      els.ollamaList.replaceChildren();
      if (!data.online) {
        els.ollamaList.textContent = "Ollama not running on 127.0.0.1:11434. Start it with: ollama serve";
        return;
      }
      if (!data.models || data.models.length === 0) {
        els.ollamaList.textContent = "Ollama is running, but no models are installed yet.";
        return;
      }
      const frag = document.createDocumentFragment();
      for (const m of data.models) {
        const chip = document.createElement("button");
        chip.type = "button";
        chip.className = "ollama-chip";
        chip.textContent = `${m.name} (${m.size_gb} GB)`;
        chip.addEventListener("click", () => {
          els.providerModel.value = m.name;
        });
        frag.appendChild(chip);
      }
      els.ollamaList.appendChild(frag);
    } catch {
      els.ollamaList.textContent = "Could not reach Ollama.";
    }
  }

  let currentEditorPid = null;

  // Text-to-Speech (TTS) playback & settings helpers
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
    if (btn) {
      btn.textContent = "Stop";
      btn.classList.add("speaking");
      state.activeSpeakBtn = btn;
    }
    const cleanup = () => {
      URL.revokeObjectURL(url);
      if (state.activeAudio === audio) stopSpeaking();
    };
    audio.onended = cleanup;
    audio.onerror = cleanup;
    await audio.play();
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

  function updateTtsVoiceSuggestions(engine) {
    const frag = document.createDocumentFragment();
    let list = [];
    if (engine === "browser" && "speechSynthesis" in window) {
      list = window.speechSynthesis.getVoices().map((v) => v.name);
    } else if (engine === "piper_http") {
      list = state.ttsStatus?.piper_http?.voices || ["en_US-lessac-medium", "hi_IN-pratham-medium"];
    } else if (engine === "piper_cli") {
      list = ["en_US-lessac-medium", "en_GB-alan-medium", "hi_IN-pratham-medium"];
    } else if (engine === "openai_compat") {
      list = state.ttsStatus?.kokoro_http?.voices || ["af_heart", "af_bella", "am_adam", "alloy", "nova"];
    } else if (engine === "gemini") {
      list = state.ttsStatus?.gemini_voices || ["Kore", "Puck", "Aoede", "Charon", "Fenrir", "Leda", "Zephyr"];
    }
    for (const v of list.slice(0, 60)) {
      const opt = document.createElement("option");
      opt.value = v;
      frag.appendChild(opt);
    }
    els.ttsVoiceSuggestions.replaceChildren(frag);
  }

  function syncTtsFieldsForEngine(engine, setDefaults = false) {
    const isBrowser = engine === "browser";
    const isPiperHttp = engine === "piper_http";
    const isPiperCli = engine === "piper_cli";
    const isOpenAiCompat = engine === "openai_compat";
    const isGemini = engine === "gemini";

    els.ttsBaseUrlField.hidden = isBrowser || isPiperCli;
    els.ttsModelField.hidden = isBrowser || isPiperHttp;
    els.ttsApiKeyField.hidden = !(isOpenAiCompat || isGemini);

    const pillMap = {
      browser: "Browser (0 MB)",
      piper_http: "Offline HTTP",
      piper_cli: "Offline CLI",
      openai_compat: "OpenAI-Compat",
      gemini: "Cloud API",
    };
    els.ttsStatusPill.textContent = pillMap[engine] || engine;

    if (setDefaults) {
      if (isPiperHttp) {
        els.ttsBaseUrl.value = "http://127.0.0.1:5000";
        els.ttsModel.value = "en_US-lessac-medium";
      } else if (isPiperCli) {
        els.ttsModel.value = "en_US-lessac-medium";
      } else if (isOpenAiCompat) {
        els.ttsBaseUrl.value = "http://127.0.0.1:8880/v1";
        els.ttsModel.value = "kokoro";
      } else if (isGemini) {
        els.ttsBaseUrl.value = "https://generativelanguage.googleapis.com/v1beta";
        els.ttsModel.value = "gemini-3.8-flash-lite-tts";
      }
    }

    const hintMap = {
      browser: "Zero download — uses your OS/browser built-in voices completely offline.",
      piper_http: "Recommended offline (~60 MB voice, fast CPU): run ./setup-tts.sh (Linux) or setup-tts-windows.bat (Windows), then start with --start.",
      piper_cli: "Runs Piper directly per reply without keeping a server running (slightly slower startup per message).",
      openai_compat: "Works offline with Kokoro-82M (Kokoro-FastAPI on http://127.0.0.1:8880/v1) or cloud OpenAI (https://api.openai.com/v1).",
      gemini: "Uses Gemini 3.8 Flash-Lite TTS and automatically reuses your saved Gemini API key.",
    };
    els.ttsHint.textContent = hintMap[engine] || "";
    updateTtsVoiceSuggestions(engine);
  }

  function populateTtsEditor() {
    const tts = state.config?.tts || { engine: "browser", speed: 1.0, voice: "" };
    els.ttsEngine.value = tts.engine || "browser";
    els.ttsSpeed.value = tts.speed ?? 1.0;
    els.ttsSpeedVal.textContent = `${Number(tts.speed ?? 1.0).toFixed(2).replace(/\.00$/, ".0")}×`;
    els.ttsVoice.value = tts.voice || "";
    els.ttsBaseUrl.value = tts.base_url || "http://127.0.0.1:5000";
    els.ttsModel.value = tts.model || "en_US-lessac-medium";
    els.ttsApiKey.value = "";
    els.ttsApiKeyStatus.textContent = tts.has_api_key
      ? `(Saved: ${tts.api_key_masked})`
      : "(optional — reuses saved Gemini/OpenAI key)";
    els.testTtsStatus.textContent = "";
    els.testTtsStatus.className = "test-status";
    syncTtsFieldsForEngine(els.ttsEngine.value, false);
  }

  async function detectLocalTts() {
    els.testTtsStatus.textContent = "Checking local TTS...";
    els.testTtsStatus.className = "test-status";
    try {
      const data = await apiJson("/api/tts/status");
      state.ttsStatus = data;
      const parts = [];
      parts.push(`Piper CLI: ${data.piper_cli?.installed ? "installed" : "not found"}`);
      parts.push(`Piper HTTP (:5000): ${data.piper_http?.online ? "online" : "offline"}`);
      parts.push(`Kokoro (:8880): ${data.kokoro_http?.online ? "online" : "offline"}`);
      els.testTtsStatus.textContent = parts.join(" · ");
      const anyUp = data.piper_cli?.installed || data.piper_http?.online || data.kokoro_http?.online;
      els.testTtsStatus.className = `test-status ${anyUp ? "ok" : ""}`;
      updateTtsVoiceSuggestions(els.ttsEngine.value);
    } catch (err) {
      els.testTtsStatus.textContent = err.message;
      els.testTtsStatus.className = "test-status err";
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

  async function openSettings() {
    try {
      state.config = await apiJson("/api/config");
      updateProviderBadge();
    } catch (err) {
      if (!state.config) {
        showToast(`Failed to read settings: ${err.message}`, "err");
        return;
      }
      showToast("Showing cached settings (refresh failed).", "err");
    }
    state.draftProviders = {};
    renderProviderOptions();
    currentEditorPid = state.config.active_provider;
    els.activeProvider.value = currentEditorPid;
    els.executionMode.value = state.config.execution_mode || "ask";
    els.workspaceDir.value = state.config.workspace_dir || "";
    els.settingTemp.value = state.config.temperature ?? 0.3;
    els.settingMaxTokens.value = state.config.max_tokens ?? 2048;
    els.settingMaxSteps.value = state.config.max_steps ?? 8;
    els.settingSysPrompt.value = state.config.system_prompt || "";
    els.configPathHint.textContent = state.config.config_path
      ? `Settings & API keys saved locally in: ${state.config.config_path}`
      : "";
    populateProviderEditor(currentEditorPid);
    populateTtsEditor();
    els.settingsDialog.showModal();
  }

  function closeMobileSidebar() {
    els.shell.classList.remove("mobile-sidebar-open");
    els.mobileBackdrop.hidden = true;
  }

  // Event Wiring
  els.activeProvider.addEventListener("change", (e) => {
    captureCurrentDraft(currentEditorPid);
    currentEditorPid = e.target.value;
    populateProviderEditor(currentEditorPid);
  });

  els.toggleKeyVisBtn.addEventListener("click", async () => {
    const pid = currentEditorPid;
    if (els.providerApiKey.type === "text") {
      els.providerApiKey.type = "password";
      els.toggleKeyVisBtn.textContent = "Show";
      return;
    }
    if (!els.providerApiKey.value && state.config.providers?.[pid]?.has_api_key) {
      try {
        const res = await apiJson("/api/config/reveal", {
          method: "POST",
          body: JSON.stringify({ provider_id: pid }),
        });
        els.providerApiKey.value = res.api_key || "";
        state.revealedKeyFor = pid;
      } catch (err) {
        els.apiKeyHint.textContent = `Could not reveal key: ${err.message}`;
        return;
      }
    }
    els.providerApiKey.type = "text";
    els.toggleKeyVisBtn.textContent = "Hide";
  });

  els.providerApiKey.addEventListener("input", () => {
    const pid = currentEditorPid;
    const hasSaved = Boolean(state.config?.providers?.[pid]?.has_api_key);
    els.toggleKeyVisBtn.hidden = !hasSaved && !els.providerApiKey.value;
  });

  els.clearKeyBtn.addEventListener("click", async () => {
    const pid = currentEditorPid;
    state.config = await apiJson("/api/config", {
      method: "POST",
      body: JSON.stringify({ providers: { [pid]: { clear_api_key: true } } }),
    });
    if (state.draftProviders[pid]) delete state.draftProviders[pid].api_key;
    state.revealedKeyFor = null;
    renderProviderOptions();
    els.activeProvider.value = pid;
    populateProviderEditor(pid);
    els.apiKeyHint.textContent = "Saved API key removed.";
    updateProviderBadge();
  });

  els.testConnBtn.addEventListener("click", async () => {
    const pid = currentEditorPid;
    els.testConnBtn.disabled = true;
    els.testConnStatus.textContent = "Testing...";
    els.testConnStatus.className = "test-status";
    try {
      const payload = {
        provider_id: pid,
        base_url: els.providerBaseUrl.value.trim(),
        model: els.providerModel.value.trim(),
      };
      const typedKey = els.providerApiKey.value.trim();
      if (typedKey) payload.api_key = typedKey;
      const res = await apiJson("/api/config/test", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      els.testConnStatus.textContent = res.message || (res.ok ? "Connected!" : "Failed.");
      els.testConnStatus.className = `test-status ${res.ok ? "ok" : "err"}`;
    } catch (err) {
      els.testConnStatus.textContent = err.message;
      els.testConnStatus.className = "test-status err";
    } finally {
      els.testConnBtn.disabled = false;
    }
  });

  els.refreshOllamaBtn.addEventListener("click", refreshOllamaModels);
  els.openSettingsBtn.addEventListener("click", openSettings);
  els.providerBadge.addEventListener("click", openSettings);
  els.closeSettingsBtn.addEventListener("click", () => els.settingsDialog.close());
  els.cancelSettingsBtn.addEventListener("click", () => els.settingsDialog.close());

  els.ttsEngine.addEventListener("change", (e) => {
    syncTtsFieldsForEngine(e.target.value, true);
  });

  els.ttsSpeed.addEventListener("input", () => {
    els.ttsSpeedVal.textContent = `${Number(els.ttsSpeed.value).toFixed(2).replace(/\.00$/, ".0")}×`;
  });

  els.detectTtsBtn.addEventListener("click", detectLocalTts);

  els.testTtsBtn.addEventListener("click", async () => {
    stopSpeaking();
    const engine = els.ttsEngine.value;
    const speed = Number(els.ttsSpeed.value || 1.0);
    const voice = els.ttsVoice.value.trim();
    const sample = "Hello from LocalDesk AI! Your voice model is ready.";
    if (engine === "browser") {
      els.testTtsStatus.textContent = "Playing browser voice...";
      els.testTtsStatus.className = "test-status ok";
      speakWithBrowser(sample, voice, speed, null);
      return;
    }
    els.testTtsBtn.disabled = true;
    els.testTtsStatus.textContent = "Generating audio...";
    els.testTtsStatus.className = "test-status";
    try {
      const payload = {
        engine,
        voice,
        speed,
        base_url: els.ttsBaseUrl.value.trim(),
        model: els.ttsModel.value.trim(),
        text: sample,
      };
      const typedKey = els.ttsApiKey.value.trim();
      if (typedKey) payload.api_key = typedKey;
      const res = await fetch("/api/tts/test", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(errData.error || `HTTP ${res.status}`);
      }
      const blob = await res.blob();
      els.testTtsStatus.textContent = "Playing test audio...";
      els.testTtsStatus.className = "test-status ok";
      await playAudioBlob(blob, null);
    } catch (err) {
      els.testTtsStatus.textContent = err.message;
      els.testTtsStatus.className = "test-status err";
    } finally {
      els.testTtsBtn.disabled = false;
    }
  });

  els.autoSpeakToggle.addEventListener("change", async () => {
    try {
      state.config = await apiJson("/api/config", {
        method: "POST",
        body: JSON.stringify({ tts: { auto_speak: els.autoSpeakToggle.checked } }),
      });
      showToast(els.autoSpeakToggle.checked ? "Auto-Speak enabled." : "Auto-Speak turned off.");
    } catch (err) {
      showToast(`Could not save Voice toggle: ${err.message}`, "err");
    }
  });

  els.settingsForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    captureCurrentDraft(currentEditorPid);
    const ttsPayload = {
      engine: els.ttsEngine.value,
      auto_speak: Boolean(els.autoSpeakToggle?.checked),
      speed: Number(els.ttsSpeed.value || 1.0),
      voice: els.ttsVoice.value.trim(),
      base_url: els.ttsBaseUrl.value.trim(),
      model: els.ttsModel.value.trim(),
    };
    const newTtsKey = els.ttsApiKey.value.trim();
    if (newTtsKey) ttsPayload.api_key = newTtsKey;

    const payload = {
      active_provider: currentEditorPid,
      execution_mode: els.executionMode.value,
      workspace_dir: els.workspaceDir.value.trim(),
      temperature: Number(els.settingTemp.value || 0.3),
      max_tokens: Number(els.settingMaxTokens.value || 2048),
      max_steps: Number(els.settingMaxSteps.value || 8),
      system_prompt: els.settingSysPrompt.value,
      providers: {},
      tts: ttsPayload,
    };
    for (const [pid, draft] of Object.entries(state.draftProviders)) {
      payload.providers[pid] = { ...draft };
    }
    try {
      state.config = await apiJson("/api/config", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      state.draftProviders = {};
      state.revealedKeyFor = null;
      updateProviderBadge();
      els.settingsDialog.close();
      showToast("Settings, API keys & TTS saved.");
    } catch (err) {
      els.testConnStatus.textContent = `Save failed: ${err.message}`;
      els.testConnStatus.className = "test-status err";
    }
  });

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
    const text = els.promptInput.value.trim();
    if (!text) return;
    els.promptInput.value = "";
    els.promptInput.style.height = "auto";
    sendChat(text);
  });

  els.promptInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      els.chatForm.requestSubmit();
    }
  });

  // Coalesced textarea auto-resize (prevents layout thrashing)
  els.promptInput.addEventListener("input", () => {
    if (state.resizeRaf) return;
    state.resizeRaf = requestAnimationFrame(() => {
      state.resizeRaf = 0;
      els.promptInput.style.height = "auto";
      els.promptInput.style.height = `${Math.min(180, els.promptInput.scrollHeight)}px`;
    });
  });

  document.addEventListener("keydown", (e) => {
    if (e.altKey && e.key.toLowerCase() === "n") {
      e.preventDefault();
      createNewChat();
    }
  });

  for (const btn of document.querySelectorAll(".quick-btn")) {
    btn.addEventListener("click", () => sendChat(btn.dataset.prompt || ""));
  }

  // Parallel initial load
  Promise.all([loadConfig(), loadConversations(), loadTasks(), loadHealth()]);
})();
