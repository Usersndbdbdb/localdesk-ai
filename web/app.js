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
    voiceTurnText: "",
    voiceContinueRounds: 0,
    voiceForceSend: false,
    voiceCancelled: false,
    voiceContinuationMode: false,
    voiceNoSpeechTimer: 0,
    voiceGraceTimer: 0,
    voiceGraceDeadline: 0,
    vadAudioCtx: null,
    vadTimerId: 0,
    vadNoiseFloor: 0.01,
    vadHeardSpeech: false,
    vadSpeechStartMs: 0,
    vadLastSpeechMs: 0,
    browserSilenceTimer: 0,
    isScanningScreen: false,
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
    signOutBtn: $("sign-out-btn"),
    voiceStatusBar: $("voice-status-bar"),
    voiceLevelFill: $("voice-level-fill"),
    voiceStatusText: $("voice-status-text"),
    voiceSendNowBtn: $("voice-send-now-btn"),
    voiceCancelBtn: $("voice-cancel-btn"),
    chatForm: $("chat-form"),
    scanScreenBtn: $("scan-screen-btn"),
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

  function redirectToLogin() {
    const next = `${location.pathname}${location.search}${location.hash}`;
    location.replace(`/login?next=${encodeURIComponent(next)}`);
  }

  function buildHttpError(res, data, { skipAuthRedirect = false } = {}) {
    if (res.status === 401 && !skipAuthRedirect) {
      redirectToLogin();
    }
    let msg = data.error || `HTTP ${res.status}`;
    if (res.status === 429) {
      const hdr = Number.parseInt(res.headers.get("Retry-After") || "", 10);
      const bodySec = Number.parseInt(String(data.retry_after || ""), 10);
      const waitSec = Number.isFinite(hdr) && hdr > 0 ? hdr : Number.isFinite(bodySec) && bodySec > 0 ? bodySec : 60;
      msg = `Rate limit reached. Please wait ${waitSec}s and try again.`;
    } else if (res.status === 503) {
      const hdr = Number.parseInt(res.headers.get("Retry-After") || "", 10);
      const suffix = Number.isFinite(hdr) && hdr > 0 ? ` Retry in ${hdr}s.` : "";
      msg = `${data.error || "Server is busy."}${suffix}`;
    }
    const err = new Error(msg);
    err.status = res.status;
    err.data = data;
    return err;
  }

  async function apiJson(url, opts = {}) {
    const { skipAuthRedirect = false, ...fetchOpts } = opts;
    const headers = { ...(fetchOpts.headers || {}) };
    if (fetchOpts.body !== undefined && !("Content-Type" in headers)) {
      headers["Content-Type"] = "application/json";
    }
    const res = await fetch(url, { ...fetchOpts, headers });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw buildHttpError(res, data, { skipAuthRedirect });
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
      const data = await apiJson("/api/system");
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
        throw buildHttpError(res, errData);
      }

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      const processRawEvent = (rawEvent) => {
        if (!rawEvent.trim()) return;
        let evType = "message";
        const dataLines = [];
        for (const line of rawEvent.split("\n")) {
          if (!line || line.startsWith(":")) continue;
          if (line.startsWith("event:")) evType = line.slice(6).trim();
          else if (line.startsWith("data:")) dataLines.push(line.slice(5).trimStart());
        }
        if (dataLines.length === 0) return;
        let payload = {};
        try {
          payload = JSON.parse(dataLines.join("\n"));
        } catch {
          return;
        }

        if (evType === "session") {
          if (payload.conversation_id) state.currentConvId = payload.conversation_id;
        } else if (evType === "thinking") {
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
          const rawTier = String(payload.risk_tier || "").toLowerCase();
          const tier = ["safe", "restricted", "privileged"].includes(rawTier) ? rawTier : "normal";
          tc.card.classList.add("approval-card", `approval-${tier}`);

          if (payload.risk_tier || payload.risk_reason) {
            const metaRow = document.createElement("div");
            metaRow.className = "risk-meta";

            const badge = document.createElement("span");
            badge.className = `risk-badge risk-${tier}`;
            const labelMap = {
              safe: "✓ Safe",
              restricted: "! Restricted",
              privileged: "▲ Privileged",
              normal: "• Standard",
            };
            badge.textContent = labelMap[tier] || labelMap.normal;
            metaRow.appendChild(badge);

            if (payload.risk_reason) {
              const reason = document.createElement("span");
              reason.className = "risk-reason";
              reason.textContent = String(payload.risk_reason);
              metaRow.appendChild(reason);
            }

            const headEl = tc.card.querySelector(".tool-card-head");
            if (headEl && headEl.nextSibling) {
              tc.card.insertBefore(metaRow, headEl.nextSibling);
            } else {
              tc.card.appendChild(metaRow);
            }
          }

          const actions = document.createElement("div");
          actions.className = "approval-actions";
          const approveBtn = document.createElement("button");
          approveBtn.type = "button";
          approveBtn.className = tier === "privileged" ? "btn btn-danger btn-sm" : "btn btn-primary btn-sm";
          approveBtn.textContent = "Approve & Run";
          const denyBtn = document.createElement("button");
          denyBtn.type = "button";
          denyBtn.className = "btn btn-danger-ghost btn-sm";
          denyBtn.textContent = "Deny";

          const decide = async (approved) => {
            approveBtn.disabled = true;
            denyBtn.disabled = true;
            tc.status.textContent = approved ? "Running..." : "Denied";
            try {
              await apiJson("/api/approve", {
                method: "POST",
                body: JSON.stringify({ approval_id: payload.approval_id, approved }),
              });
            } catch (err) {
              approveBtn.disabled = false;
              denyBtn.disabled = false;
              tc.status.textContent = "Approval failed";
              showToast(`Could not submit approval: ${err.message}`, "err");
            }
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
          tc.card.querySelector(".approval-actions")?.remove();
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
          document.querySelectorAll(".approval-actions").forEach((el) => el.remove());
          appendMessage("assistant", payload.message || "Unknown error", { isError: true });
        } else if (evType === "done") {
          if (thinkingCard.card.isConnected) thinkingCard.card.remove();
          document.querySelectorAll(".approval-actions").forEach((el) => el.remove());
        }
      };

      while (true) {
        const { value, done } = await reader.read();
        if (done) {
          buffer += decoder.decode();
          break;
        }
        buffer += decoder.decode(value, { stream: true });
        buffer = buffer.replace(/\r\n/g, "\n").replace(/\r/g, "\n");

        let sep;
        while ((sep = buffer.indexOf("\n\n")) !== -1) {
          const rawEvent = buffer.slice(0, sep);
          buffer = buffer.slice(sep + 2);
          processRawEvent(rawEvent);
        }
      }
      if (buffer.trim()) processRawEvent(buffer);
      if (thinkingCard.card.isConnected) thinkingCard.card.remove();
    } catch (err) {
      document.querySelectorAll(".thinking-dot").forEach((d) => d.closest(".tool-card")?.remove());
      document.querySelectorAll(".approval-actions").forEach((el) => el.remove());
      if (err.name === "AbortError") {
        appendMessage("assistant", "Stopped.", { isError: false });
      } else {
        appendMessage("assistant", `Request failed: ${err.message}`, { isError: true });
      }
    } finally {
      state.abortCtrl = null;
      setSendingUI(false);
      await loadConversations().catch(() => {});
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
        throw buildHttpError(res, errData);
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

  function setVoiceBar(mode, text, { showSendNow = false } = {}) {
    if (!els.voiceStatusBar) return;
    if (!mode || mode === "idle") {
      els.voiceStatusBar.hidden = true;
      els.voiceStatusBar.classList.remove("recording", "waiting", "transcribing");
      if (els.voiceLevelFill) els.voiceLevelFill.style.width = "0%";
      return;
    }
    els.voiceStatusBar.hidden = false;
    els.voiceStatusBar.classList.toggle("recording", mode === "recording");
    els.voiceStatusBar.classList.toggle("waiting", mode === "waiting");
    els.voiceStatusBar.classList.toggle("transcribing", mode === "transcribing");
    if (els.voiceStatusText) els.voiceStatusText.textContent = text;
    if (els.voiceSendNowBtn) els.voiceSendNowBtn.hidden = !showSendNow;
  }

  function setMicUI(mode) {
    if (!els.micBtn) return;
    els.micBtn.classList.toggle("recording", mode === "recording");
    els.micBtn.classList.toggle("waiting", mode === "waiting");
    els.micBtn.classList.toggle("transcribing", mode === "transcribing");
    els.micBtn.setAttribute("aria-pressed", String(mode === "recording" || mode === "waiting"));
    els.micBtn.disabled = mode === "transcribing";
    if (mode === "recording") {
      els.micBtn.setAttribute("aria-label", "Stop recording");
      els.micBtn.title = "Stop listening and transcribe (Alt+M)";
    } else if (mode === "waiting") {
      els.micBtn.setAttribute("aria-label", "Stop waiting and send");
      els.micBtn.title = "Listening for more — click to finish (Alt+M)";
    } else if (mode === "transcribing") {
      els.micBtn.setAttribute("aria-label", "Transcribing audio");
      els.micBtn.title = "Transcribing audio...";
    } else {
      els.micBtn.setAttribute("aria-label", "Start voice input");
      els.micBtn.title = "Speak message (Alt+M)";
    }
  }

  function clearVoiceTimers() {
    if (state.voiceNoSpeechTimer) {
      clearTimeout(state.voiceNoSpeechTimer);
      state.voiceNoSpeechTimer = 0;
    }
    if (state.voiceGraceTimer) {
      clearTimeout(state.voiceGraceTimer);
      state.voiceGraceTimer = 0;
    }
    if (state.browserSilenceTimer) {
      clearTimeout(state.browserSilenceTimer);
      state.browserSilenceTimer = 0;
    }
  }

  function stopVadMonitor() {
    if (state.vadTimerId) {
      clearInterval(state.vadTimerId);
      state.vadTimerId = 0;
    }
    if (state.vadAudioCtx) {
      const ctx = state.vadAudioCtx;
      state.vadAudioCtx = null;
      ctx.close?.().catch(() => {});
    }
    if (els.voiceLevelFill) els.voiceLevelFill.style.width = "0%";
  }

  function stopMicTracks() {
    stopVadMonitor();
    if (state.mediaStream) {
      state.mediaStream.getTracks().forEach((t) => t.stop());
      state.mediaStream = null;
    }
  }

  function resetVoiceTurn() {
    clearVoiceTimers();
    state.voiceTurnText = "";
    state.voiceContinueRounds = 0;
    state.voiceForceSend = false;
    state.voiceCancelled = false;
    state.voiceContinuationMode = false;
    state.voiceGraceDeadline = 0;
    state.vadHeardSpeech = false;
    state.vadSpeechStartMs = 0;
    state.vadLastSpeechMs = 0;
  }

  function isClientIncompleteUtterance(text) {
    const raw = String(text || "").trim();
    if (!raw) return false;
    if (/(?:\.\.\.|…|[,;:\-—–])$/.test(raw)) return true;
    const hadQOrExcl = /[?!]$/.test(raw);
    const norm = raw.replace(/[.!?\s]+$/g, "").replace(/\s+/g, " ").toLowerCase().trim();
    if (!norm) return false;
    const fillers = new Set([
      "um", "uh", "er", "ah", "hmm", "hm", "erm", "uhh", "umm",
      "wait", "hold on", "just a second", "one second", "one moment",
      "let me think", "hey shuma", "ok shuma", "okay shuma", "shuma",
      "actually", "well", "so",
    ]);
    if (fillers.has(norm)) return true;
    const words = norm.match(/[a-z0-9']+/g) || [];
    if (!words.length) return false;
    if (hadQOrExcl && words.length >= 2) return false;
    const completePhrasals = new Set([
      "log in", "sign in", "zoom in", "check in", "turn on", "switch on", "power on",
    ]);
    if (words.length >= 2 && completePhrasals.has(`${words[words.length - 2]} ${words[words.length - 1]}`)) {
      return false;
    }
    const phrases = [
      "can you", "could you", "would you", "will you", "i want to", "i need to",
      "help me", "tell me", "show me", "open the", "check the", "hold on",
      "wait a", "just a", "for example", "such as", "instead of", "kind of",
      "sort of", "going to", "trying to", "want to", "need to", "have to",
    ];
    if (phrases.some((p) => norm.endsWith(p))) return true;
    const trailing = new Set([
      "and", "but", "or", "nor", "so", "because", "if", "unless", "although", "though",
      "while", "when", "whenever", "where", "whereas", "since", "until", "before", "after",
      "that", "which", "who", "whom", "whose", "whether", "to", "for", "of", "with",
      "without", "about", "into", "from", "by", "between", "through", "during", "toward",
      "towards", "against", "among", "around", "the", "a", "an", "my", "your", "his", "her",
      "our", "their", "this", "these", "those", "called", "named", "like", "such", "than",
      "um", "uh", "er", "ah", "hmm", "hm", "erm", "uhh", "umm", "in", "on", "at",
    ]);
    return trailing.has(words[words.length - 1]);
  }

  function resizePromptInput() {
    if (state.resizeRaf) return;
    state.resizeRaf = requestAnimationFrame(() => {
      state.resizeRaf = 0;
      els.promptInput.style.height = "auto";
      els.promptInput.style.height = `${Math.min(180, els.promptInput.scrollHeight)}px`;
    });
  }

  function getSttSettings() {
    const s = state.config?.stt || {};
    const silenceMs = Math.max(600, Math.min(5000, Number(s.silence_ms) || 1500));
    return {
      engine: s.engine || "browser",
      language: s.language || "en",
      autoSend: Boolean(s.auto_send),
      vadAutoStop: s.vad_auto_stop !== false,
      silenceMs,
      smartContinue: s.smart_continue !== false,
      continueWaitMs: Math.min(6000, Math.max(2800, silenceMs + 1800)),
    };
  }

  function renderDraftTranscript(combined) {
    const prefix = state.dictationBaseText.trim();
    const clean = String(combined || "").trim();
    if (!clean) {
      els.promptInput.value = state.dictationBaseText;
    } else {
      els.promptInput.value = prefix ? `${prefix} ${clean}` : clean;
    }
    resizePromptInput();
  }

  function finalizeVoiceTurn(forceSend = false) {
    const cancelled = state.voiceCancelled;
    const text = state.voiceTurnText.trim();
    const autoSend = getSttSettings().autoSend;
    const baseText = state.dictationBaseText;

    clearVoiceTimers();
    stopRecordTimer();
    setVoiceBar("idle");
    setMicUI("idle");
    resetVoiceTurn();

    if (cancelled) {
      els.promptInput.value = baseText;
      resizePromptInput();
      announceLive("Voice input cancelled.");
      return;
    }

    if (text) {
      const prefix = baseText.trim();
      els.promptInput.value = prefix ? `${prefix} ${text}` : text;
      resizePromptInput();
      els.promptInput.focus();
      if ((forceSend || autoSend) && !state.isSending && els.promptInput.value.trim()) {
        els.chatForm.requestSubmit();
      } else {
        announceLive("Voice input ready.");
      }
    }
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

  function startVadMonitor(stream, { isContinuation, silenceMs, continueWaitMs, onAutoStop, onGraceTimeout }) {
    stopVadMonitor();
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return false;
    try {
      const ctx = new AudioCtx();
      const src = ctx.createMediaStreamSource(stream);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 1024;
      src.connect(analyser);
      const data = new Uint8Array(analyser.fftSize);
      state.vadAudioCtx = ctx;
      state.vadNoiseFloor = 0.008;
      state.vadHeardSpeech = false;
      state.vadSpeechStartMs = 0;
      state.vadLastSpeechMs = 0;
      const startMs = Date.now();
      state.voiceGraceDeadline = isContinuation ? startMs + continueWaitMs : 0;
      let fired = false;

      state.vadTimerId = setInterval(() => {
        if (fired || !state.isRecording) return;
        analyser.getByteTimeDomainData(data);
        let sumSq = 0;
        for (let i = 0; i < data.length; i++) {
          const norm = (data[i] - 128) / 128;
          sumSq += norm * norm;
        }
        const rms = Math.sqrt(sumSq / data.length);
        const now = Date.now();
        if (els.voiceLevelFill) {
          els.voiceLevelFill.style.width = `${Math.min(100, Math.round(rms * 520))}%`;
        }

        // Adapt ambient noise floor during quiet periods
        if (!state.vadHeardSpeech && now - startMs < 450) {
          state.vadNoiseFloor = Math.min(0.035, state.vadNoiseFloor * 0.8 + rms * 0.2);
        }
        const threshold = Math.max(0.018, state.vadNoiseFloor * 2.6);

        if (rms > threshold) {
          if (!state.vadHeardSpeech) {
            state.vadHeardSpeech = true;
            state.vadSpeechStartMs = now;
            setMicUI("recording");
          }
          state.vadLastSpeechMs = now;
          setVoiceBar("recording", isContinuation ? "Continuing…" : "Speaking…", {
            showSendNow: Boolean(state.voiceTurnText || state.vadHeardSpeech),
          });
        } else if (state.vadHeardSpeech) {
          const spokenMs = state.vadLastSpeechMs - state.vadSpeechStartMs;
          const silentMs = now - state.vadLastSpeechMs;
          if (spokenMs >= 180) {
            const rem = Math.max(0, (silenceMs - silentMs) / 1000);
            setVoiceBar("waiting", `Pause detected — checking in ${rem.toFixed(1)}s…`, {
              showSendNow: true,
            });
            if (silentMs >= silenceMs) {
              fired = true;
              onAutoStop();
            }
          } else if (silentMs > 900) {
            // Brief click/cough burst, keep listening cleanly
            state.vadHeardSpeech = false;
          }
        } else if (isContinuation) {
          const rem = Math.max(0, (state.voiceGraceDeadline - now) / 1000);
          setVoiceBar("waiting", `Sounds unfinished — keep speaking (${rem.toFixed(1)}s)…`, {
            showSendNow: Boolean(state.voiceTurnText),
          });
          if (now >= state.voiceGraceDeadline) {
            fired = true;
            onGraceTimeout();
          }
        } else if (now - startMs > 15000) {
          fired = true;
          onGraceTimeout();
        }
      }, 80);
      return true;
    } catch {
      return false;
    }
  }

  function startBrowserDictation({ isContinuation = false } = {}) {
    const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRec) {
      showToast(
        "Browser voice input is not supported here. Switch STT Engine to Whisper HTTP (Offline) or Gemini 3.5 Transcribe in Settings.",
        "err",
        5200
      );
      return;
    }
    stopSpeaking();
    const stt = getSttSettings();
    if (!isContinuation) {
      resetVoiceTurn();
      state.dictationBaseText = els.promptInput.value;
    }
    state.voiceContinuationMode = isContinuation;

    const rec = new SpeechRec();
    const langCfg = stt.language.trim();
    rec.lang = !langCfg || langCfg.toLowerCase() === "auto" ? "en-US" : langCfg;
    rec.interimResults = true;
    rec.continuous = true;

    let sessionFinal = "";
    let latestCombined = "";
    state.recognition = rec;
    state.isRecording = true;
    setMicUI(isContinuation ? "waiting" : "recording");
    if (!isContinuation) startRecordTimer();
    setVoiceBar(
      isContinuation ? "waiting" : "recording",
      isContinuation ? "Sounds unfinished — keep speaking…" : "Listening…",
      { showSendNow: Boolean(state.voiceTurnText) }
    );
    announceLive(isContinuation ? "Waiting for more speech." : "Listening for voice input.");

    const scheduleSilenceDecision = () => {
      if (!stt.vadAutoStop || !state.isRecording) return;
      clearTimeout(state.browserSilenceTimer);
      const previewText = [state.voiceTurnText, latestCombined].filter(Boolean).join(" ").trim();
      const incomplete = stt.smartContinue && isClientIncompleteUtterance(previewText) && state.voiceContinueRounds < 2;
      const waitMs = incomplete ? stt.continueWaitMs : stt.silenceMs;
      setVoiceBar(
        incomplete ? "waiting" : "recording",
        incomplete
          ? `Sounds unfinished — waiting ${(waitMs / 1000).toFixed(1)}s for more…`
          : `Pause detected — finishing in ${(waitMs / 1000).toFixed(1)}s…`,
        { showSendNow: Boolean(previewText) }
      );
      state.browserSilenceTimer = setTimeout(() => {
        if (!state.isRecording) return;
        if (incomplete) state.voiceContinueRounds += 1;
        stopVoiceInput();
      }, waitMs);
    };

    rec.onresult = (event) => {
      let interimText = "";
      for (let i = event.resultIndex; i < event.results.length; i++) {
        const chunk = event.results[i][0]?.transcript || "";
        if (event.results[i].isFinal) {
          sessionFinal += (sessionFinal ? " " : "") + chunk.trim();
        } else {
          interimText += chunk;
        }
      }
      latestCombined = [sessionFinal, interimText.trim()].filter(Boolean).join(" ");
      renderDraftTranscript([state.voiceTurnText, latestCombined].filter(Boolean).join(" "));
      if (latestCombined) scheduleSilenceDecision();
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
      clearTimeout(state.browserSilenceTimer);
      const wasRecording = state.isRecording;
      state.isRecording = false;
      state.recognition = null;

      if (state.voiceCancelled) {
        finalizeVoiceTurn(false);
        return;
      }

      const chunk = (sessionFinal || latestCombined).trim();
      if (chunk) {
        state.voiceTurnText = [state.voiceTurnText, chunk].filter(Boolean).join(" ").trim();
        renderDraftTranscript(state.voiceTurnText);
      }

      if (
        wasRecording &&
        !state.voiceForceSend &&
        stt.smartContinue &&
        stt.vadAutoStop &&
        state.voiceTurnText &&
        !chunk &&
        isContinuation
      ) {
        finalizeVoiceTurn(false);
        return;
      }

      finalizeVoiceTurn(state.voiceForceSend);
    };

    try {
      rec.start();
    } catch (err) {
      state.isRecording = false;
      state.recognition = null;
      finalizeVoiceTurn(false);
      showToast(`Could not start microphone: ${err.message}`, "err");
    }
  }

  async function startMediaRecording({ isContinuation = false } = {}) {
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      showToast("Microphone recording is unavailable in this browser context.", "err");
      return;
    }
    stopSpeaking();
    const stt = getSttSettings();
    if (!isContinuation) {
      resetVoiceTurn();
      state.dictationBaseText = els.promptInput.value;
    }
    state.voiceContinuationMode = isContinuation;

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      state.mediaStream = stream;
      state.recordChunks = [];

      const mimeCandidates = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/mp4"];
      const preferredMime = mimeCandidates.find((m) => MediaRecorder.isTypeSupported?.(m)) || "";
      const recorder = preferredMime ? new MediaRecorder(stream, { mimeType: preferredMime }) : new MediaRecorder(stream);
      state.mediaRecorder = recorder;
      let graceExpired = false;

      recorder.ondataavailable = (ev) => {
        if (ev.data && ev.data.size > 0) state.recordChunks.push(ev.data);
      };

      recorder.onstop = async () => {
        stopMicTracks();
        state.isRecording = false;
        state.mediaRecorder = null;
        const rawBlob = new Blob(state.recordChunks, { type: recorder.mimeType || "audio/webm" });
        state.recordChunks = [];

        if (state.voiceCancelled) {
          finalizeVoiceTurn(false);
          return;
        }
        if (graceExpired || (isContinuation && state.voiceForceSend && !state.vadHeardSpeech)) {
          finalizeVoiceTurn(state.voiceForceSend);
          return;
        }
        if (stt.vadAutoStop && !state.vadHeardSpeech && !state.voiceForceSend && rawBlob.size < 25000) {
          if (state.voiceTurnText) {
            finalizeVoiceTurn(false);
          } else {
            stopRecordTimer();
            setVoiceBar("idle");
            setMicUI("idle");
            resetVoiceTurn();
          }
          return;
        }
        if (rawBlob.size < 200) {
          if (state.voiceTurnText) {
            finalizeVoiceTurn(false);
          } else {
            stopRecordTimer();
            setVoiceBar("idle");
            setMicUI("idle");
            resetVoiceTurn();
            showToast("Recording was too short. Try again.", "err");
          }
          return;
        }

        state.isTranscribing = true;
        setMicUI("transcribing");
        setVoiceBar("transcribing", "Transcribing…", { showSendNow: false });
        announceLive("Transcribing audio...");
        let continueListening = false;
        try {
          const converted = await convertBlobToWav16k(rawBlob);
          const audioBase64 = await blobToBase64(converted.blob);
          const res = await apiJson("/api/stt/transcribe", {
            method: "POST",
            body: JSON.stringify({
              audio_base64: audioBase64,
              mime_type: converted.mimeType,
              filename: converted.filename,
              language: stt.language,
            }),
          });
          if (state.voiceCancelled) {
            finalizeVoiceTurn(false);
            return;
          }
          const text = String(res.text || "").trim();
          if (text) {
            state.voiceTurnText = [state.voiceTurnText, text].filter(Boolean).join(" ").trim();
            renderDraftTranscript(state.voiceTurnText);
          } else if (!state.voiceTurnText) {
            showToast("No speech detected in that clip.", "err");
            announceLive("No speech detected.");
            stopRecordTimer();
            setVoiceBar("idle");
            setMicUI("idle");
            resetVoiceTurn();
            return;
          }

          const isIncomplete =
            typeof res.incomplete === "boolean"
              ? res.incomplete
              : isClientIncompleteUtterance(state.voiceTurnText);
          const shouldContinue =
            !state.voiceForceSend &&
            stt.smartContinue &&
            stt.vadAutoStop &&
            Boolean(text) &&
            isIncomplete &&
            state.voiceContinueRounds < 2;

          if (shouldContinue) {
            state.voiceContinueRounds += 1;
            continueListening = true;
          } else {
            finalizeVoiceTurn(state.voiceForceSend);
          }
        } catch (err) {
          showToast(`STT error: ${err.message}`, "err", 5200);
          announceLive(`Speech transcription failed: ${err.message}`);
          stopRecordTimer();
          setVoiceBar("idle");
          setMicUI("idle");
          resetVoiceTurn();
        } finally {
          state.isTranscribing = false;
        }
        if (continueListening && !state.voiceCancelled) {
          await startMediaRecording({ isContinuation: true });
        }
      };

      recorder.start();
      state.isRecording = true;
      setMicUI(isContinuation ? "waiting" : "recording");
      if (!isContinuation) startRecordTimer();

      const vadStarted = stt.vadAutoStop
        ? startVadMonitor(stream, {
            isContinuation,
            silenceMs: stt.silenceMs,
            continueWaitMs: stt.continueWaitMs,
            onAutoStop: () => stopVoiceInput(),
            onGraceTimeout: () => {
              graceExpired = true;
              stopVoiceInput();
            },
          })
        : false;

      if (vadStarted) {
        setVoiceBar(
          isContinuation ? "waiting" : "recording",
          isContinuation
            ? "Sounds unfinished — keep speaking…"
            : "Listening (auto-stops when you pause)…",
          { showSendNow: Boolean(state.voiceTurnText) }
        );
      } else {
        setVoiceBar("recording", "Recording — click mic to stop and transcribe.", {
          showSendNow: Boolean(state.voiceTurnText),
        });
      }
      announceLive(
        isContinuation
          ? "Sounds unfinished. Keep speaking, or pause to send."
          : stt.vadAutoStop
            ? "Listening. Pause when finished."
            : "Recording started. Click again to stop and transcribe."
      );
    } catch (err) {
      stopMicTracks();
      stopRecordTimer();
      setVoiceBar("idle");
      setMicUI("idle");
      resetVoiceTurn();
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
    clearVoiceTimers();
    stopVadMonitor();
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
        setVoiceBar("idle");
        setMicUI("idle");
      }
    } else if (state.voiceTurnText) {
      finalizeVoiceTurn(state.voiceForceSend);
    }
  }

  function sendVoiceNow() {
    state.voiceForceSend = true;
    if (state.isRecording) {
      stopVoiceInput();
    } else if (state.voiceTurnText || els.promptInput.value.trim()) {
      finalizeVoiceTurn(true);
    }
  }

  function cancelVoiceInput() {
    state.voiceCancelled = true;
    if (state.isRecording) {
      stopVoiceInput();
    } else {
      finalizeVoiceTurn(false);
    }
  }

  function toggleVoiceInput() {
    if (state.isTranscribing) return;
    if (state.isRecording) {
      state.voiceForceSend = false;
      stopVoiceInput();
      return;
    }
    const engine = state.config?.stt?.engine || "browser";
    if (engine === "browser") {
      startBrowserDictation({ isContinuation: false });
    } else {
      startMediaRecording({ isContinuation: false });
    }
  }

  async function scanScreenWithOcr() {
    if (state.isScanningScreen) return;
    state.isScanningScreen = true;
    if (els.scanScreenBtn) {
      els.scanScreenBtn.disabled = true;
      els.scanScreenBtn.classList.add("scanning");
    }
    announceLive("Capturing screen text with OCR...");
    try {
      const res = await apiJson("/api/ocr/read", {
        method: "POST",
        body: JSON.stringify({ target: "screen" }),
      });
      const text = String(res.text || "").trim();
      if (!text) {
        showToast("No readable text detected on your screen.", "err");
        announceLive("No text detected on screen.");
        return;
      }
      const existing = els.promptInput.value.trim();
      const snippet = `[Screen OCR]:\n${text}`;
      els.promptInput.value = existing ? `${existing}\n\n${snippet}` : snippet;
      resizePromptInput();
      els.promptInput.focus();
      showToast(`Screen text added (${res.engine}${res.truncated ? ", truncated" : ""}).`);
      announceLive("Screen OCR text added to message box.");
    } catch (err) {
      showToast(`OCR error: ${err.message}`, "err", 5600);
      announceLive(`OCR failed: ${err.message}`);
    } finally {
      state.isScanningScreen = false;
      if (els.scanScreenBtn) {
        els.scanScreenBtn.disabled = false;
        els.scanScreenBtn.classList.remove("scanning");
      }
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
  els.scanScreenBtn?.addEventListener("click", scanScreenWithOcr);
  els.voiceSendNowBtn?.addEventListener("click", sendVoiceNow);
  els.voiceCancelBtn?.addEventListener("click", cancelVoiceInput);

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
  els.signOutBtn?.addEventListener("click", async () => {
    els.signOutBtn.disabled = true;
    try {
      await apiJson("/api/auth/logout", { method: "POST", skipAuthRedirect: true });
    } catch {
      // redirect regardless so session state resets cleanly
    } finally {
      location.replace("/login");
    }
  });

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
    if (state.isRecording) {
      state.voiceCancelled = true;
      stopVoiceInput();
    }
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
    } else if (e.altKey && e.key.toLowerCase() === "s") {
      e.preventDefault();
      scanScreenWithOcr();
    }
  });

  for (const btn of document.querySelectorAll(".quick-btn")) {
    btn.addEventListener("click", () => sendChat(btn.dataset.prompt || ""));
  }

  window.addEventListener("pageshow", (ev) => {
    if (ev.persisted) loadConfig();
  });
  window.addEventListener("pagehide", () => {
    stopSpeaking();
    clearVoiceTimers();
    stopMicTracks();
  });

  // Parallel initial load
  Promise.all([loadConfig(), loadConversations(), loadTasks(), loadHealth()]).catch(() => {});
})();
