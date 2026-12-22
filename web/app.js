(() => {
  "use strict";

  const state = {
    config: null,
    conversations: [],
    currentConvId: null,
    isSending: false,
  };

  const els = {
    shell: document.querySelector(".app-shell"),
    convList: document.getElementById("conv-list"),
    messages: document.getElementById("messages"),
    emptyState: document.getElementById("empty-state"),
    chatTitle: document.getElementById("chat-title"),
    providerBadge: document.getElementById("provider-badge"),
    ramPill: document.getElementById("ram-pill"),
    toolsToggle: document.getElementById("tools-toggle"),
    chatForm: document.getElementById("chat-form"),
    promptInput: document.getElementById("prompt-input"),
    sendBtn: document.getElementById("send-btn"),
    newChatBtn: document.getElementById("new-chat-btn"),
    toggleSidebarBtn: document.getElementById("toggle-sidebar-btn"),
    openSettingsBtn: document.getElementById("open-settings-btn"),
    settingsDialog: document.getElementById("settings-dialog"),
    closeSettingsBtn: document.getElementById("close-settings-btn"),
    cancelSettingsBtn: document.getElementById("cancel-settings-btn"),
    settingsForm: document.getElementById("settings-form"),
    activeProvider: document.getElementById("active-provider"),
    executionMode: document.getElementById("execution-mode"),
    workspaceDir: document.getElementById("workspace-dir"),
    providerEditorTitle: document.getElementById("provider-editor-title"),
    providerModePill: document.getElementById("provider-mode-pill"),
    providerBaseUrl: document.getElementById("provider-base-url"),
    providerModel: document.getElementById("provider-model"),
    providerApiKey: document.getElementById("provider-api-key"),
    apiKeyStatus: document.getElementById("api-key-status"),
    apiKeyField: document.getElementById("api-key-field"),
    clearKeyBtn: document.getElementById("clear-key-btn"),
    ollamaBox: document.getElementById("ollama-models-box"),
    ollamaList: document.getElementById("ollama-models-list"),
    refreshOllamaBtn: document.getElementById("refresh-ollama-btn"),
  };

  // Fallback light-dismiss for browsers without <dialog closedby="any">
  if (!("closedBy" in HTMLDialogElement.prototype) && els.settingsDialog) {
    const outside = (e, dialog) => {
      const r = dialog.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    let pressedOutside = false;
    els.settingsDialog.addEventListener("pointerdown", (e) => {
      pressedOutside = outside(e, els.settingsDialog);
    });
    els.settingsDialog.addEventListener("pointerup", (e) => {
      if (pressedOutside && outside(e, els.settingsDialog)) {
        els.settingsDialog.close();
      }
    });
  }

  async function apiJson(url, opts = {}) {
    const res = await fetch(url, {
      headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
      ...opts,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.error || `HTTP ${res.status}`);
    }
    return data;
  }

  // Safe DOM-based Markdown renderer (no innerHTML)
  function renderInline(text) {
    const frag = document.createDocumentFragment();
    const tokenRe = /(`[^`]+`|\*\*[^*]+\*\*|\[[^\]]+\]\(https?:\/\/[^)]+\))/g;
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
        const pre = document.createElement("pre");
        const code = document.createElement("code");
        code.textContent = codeLines.join("\n");
        pre.appendChild(code);
        frag.appendChild(pre);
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
        !/^[-*]\s+/.test(lines[i])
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

  function scrollToBottom() {
    els.messages.scrollTop = els.messages.scrollHeight;
  }

  function appendMessage(role, content, isError = false) {
    if (els.emptyState) {
      els.emptyState.hidden = true;
    }
    const card = document.createElement("article");
    card.className = `msg ${role}${isError ? " error" : ""}`;
    const roleEl = document.createElement("div");
    roleEl.className = "msg-role";
    roleEl.textContent = role === "user" ? "You" : isError ? "Error" : "LocalDesk AI";
    const bodyEl = document.createElement("div");
    bodyEl.className = "msg-body";
    if (role === "user") {
      bodyEl.textContent = content;
    } else {
      bodyEl.appendChild(renderMarkdown(content));
    }
    card.appendChild(roleEl);
    card.appendChild(bodyEl);
    els.messages.appendChild(card);
    scrollToBottom();
    return card;
  }

  function createToolCard(name, args, statusText) {
    if (els.emptyState) {
      els.emptyState.hidden = true;
    }
    const card = document.createElement("div");
    card.className = "tool-card";

    const head = document.createElement("div");
    head.className = "tool-card-head";
    const title = document.createElement("span");
    title.textContent = `Tool: ${name}`;
    const status = document.createElement("span");
    status.textContent = statusText;
    head.appendChild(title);
    head.appendChild(status);
    card.appendChild(head);

    if (args && Object.keys(args).length > 0) {
      const pre = document.createElement("pre");
      pre.className = "tool-args";
      pre.textContent = JSON.stringify(args, null, 2);
      card.appendChild(pre);
    }

    els.messages.appendChild(card);
    scrollToBottom();
    return { card, status };
  }

  function updateProviderBadge() {
    if (!state.config) return;
    const pid = state.config.active_provider;
    const p = state.config.providers?.[pid];
    if (!p) return;
    const mode = p.offline ? "Offline" : "API";
    els.providerBadge.textContent = `${mode} · ${p.model || p.label}`;
    els.providerBadge.classList.toggle("offline", Boolean(p.offline));
  }

  async function loadHealth() {
    try {
      const data = await apiJson("/api/health");
      const ramLine = (data.system_info || "")
        .split("\n")
        .find((l) => l.startsWith("RAM Total:"));
      els.ramPill.textContent = ramLine || "Linux Desktop Ready";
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
    els.convList.replaceChildren();
    for (const c of state.conversations) {
      const row = document.createElement("div");
      row.className = `conv-item${c.id === state.currentConvId ? " active" : ""}`;
      row.addEventListener("click", () => selectConversation(c.id));

      const title = document.createElement("span");
      title.className = "conv-title";
      title.textContent = c.title || "New Chat";

      const del = document.createElement("button");
      del.type = "button";
      del.className = "conv-del";
      del.title = "Delete chat";
      del.textContent = "×";
      del.addEventListener("click", async (e) => {
        e.stopPropagation();
        await apiJson(`/api/conversations/${c.id}`, { method: "DELETE" });
        if (state.currentConvId === c.id) {
          state.currentConvId = null;
          clearMessagesUI();
        }
        await loadConversations();
      });

      row.appendChild(title);
      row.appendChild(del);
      els.convList.appendChild(row);
    }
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
    const data = await apiJson(`/api/conversations/${cid}/messages`);
    els.chatTitle.textContent = data.conversation?.title || "Chat";
    els.messages.replaceChildren();
    const msgs = data.messages || [];
    if (msgs.length === 0) {
      clearMessagesUI();
      return;
    }
    for (const m of msgs) {
      if (m.role === "user" || m.role === "assistant") {
        appendMessage(m.role, m.content);
      } else if (m.role === "tool") {
        const { card } = createToolCard(m.meta?.name || "tool", m.meta?.arguments || {}, m.meta?.status || "done");
        const out = document.createElement("pre");
        out.className = "tool-output";
        out.textContent = m.content;
        card.appendChild(out);
      }
    }
  }

  async function createNewChat() {
    const conv = await apiJson("/api/conversations", {
      method: "POST",
      body: JSON.stringify({ title: "New Chat" }),
    });
    state.currentConvId = conv.id;
    clearMessagesUI();
    await loadConversations();
    els.promptInput.focus();
  }

  async function sendChat(text) {
    if (state.isSending || !text.trim()) return;
    state.isSending = true;
    els.sendBtn.disabled = true;

    if (!state.currentConvId) {
      const conv = await apiJson("/api/conversations", {
        method: "POST",
        body: JSON.stringify({ title: "New Chat" }),
      });
      state.currentConvId = conv.id;
    }

    appendMessage("user", text);
    const thinkingCard = createToolCard("Assistant", {}, "Thinking...");
    const toolCards = new Map();

    try {
      const res = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          conversation_id: state.currentConvId,
          message: text,
          enable_tools: els.toolsToggle.checked,
        }),
      });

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
          } else if (evType === "tool_start") {
            const tc = createToolCard(payload.name, payload.arguments, "Running...");
            toolCards.set(payload.tool_id, tc);
          } else if (evType === "approval_required") {
            const tc = createToolCard(payload.name, payload.arguments, "Waiting for your approval");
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
              tc.status.textContent = approved ? "Approved, running..." : "Denied";
              await apiJson("/api/approve", {
                method: "POST",
                body: JSON.stringify({ approval_id: payload.approval_id, approved }),
              });
            };
            approveBtn.addEventListener("click", () => decide(true));
            denyBtn.addEventListener("click", () => decide(false));
            actions.appendChild(approveBtn);
            actions.appendChild(denyBtn);
            tc.card.appendChild(actions);
            toolCards.set(payload.tool_id, tc);
          } else if (evType === "tool_result") {
            const tc = toolCards.get(payload.tool_id) || createToolCard(payload.name, payload.arguments, payload.status);
            tc.status.textContent = payload.status === "completed" ? "Completed" : "Denied";
            const out = document.createElement("pre");
            out.className = "tool-output";
            out.textContent = payload.output || "";
            tc.card.appendChild(out);
            scrollToBottom();
          } else if (evType === "assistant_message") {
            thinkingCard.card.remove();
            appendMessage("assistant", payload.content || "");
          } else if (evType === "error") {
            thinkingCard.card.remove();
            appendMessage("assistant", payload.message || "Unknown error", true);
          } else if (evType === "done") {
            if (thinkingCard.card.isConnected) thinkingCard.card.remove();
          }
        }
      }
    } catch (err) {
      if (thinkingCard.card.isConnected) thinkingCard.card.remove();
      appendMessage("assistant", `Request failed: ${err.message}`, true);
    } finally {
      state.isSending = false;
      els.sendBtn.disabled = false;
      await loadConversations();
    }
  }

  // Settings Modal Logic
  function populateProviderEditor(pid) {
    const p = state.config.providers[pid];
    if (!p) return;
    els.providerEditorTitle.textContent = p.label || pid;
    els.providerModePill.textContent = p.offline ? "Offline Local" : "Cloud API";
    els.providerBaseUrl.value = p.base_url || "";
    els.providerModel.value = p.model || "";
    els.providerApiKey.value = "";
    els.apiKeyStatus.textContent = p.has_api_key ? `(Saved: ${p.api_key_masked})` : "(Not set)";
    els.apiKeyField.hidden = pid === "ollama";
    els.clearKeyBtn.hidden = pid === "ollama" || !p.has_api_key;
    els.ollamaBox.hidden = pid !== "ollama";
    if (pid === "ollama") {
      refreshOllamaModels();
    }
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
      for (const m of data.models) {
        const chip = document.createElement("button");
        chip.type = "button";
        chip.className = "ollama-chip";
        chip.textContent = `${m.name} (${m.size_gb} GB)`;
        chip.addEventListener("click", () => {
          els.providerModel.value = m.name;
        });
        els.ollamaList.appendChild(chip);
      }
    } catch {
      els.ollamaList.textContent = "Could not reach Ollama.";
    }
  }

  function openSettings() {
    if (!state.config) return;
    els.activeProvider.replaceChildren();
    for (const [pid, p] of Object.entries(state.config.providers)) {
      const opt = document.createElement("option");
      opt.value = pid;
      opt.textContent = `${p.label || pid}${p.offline ? " [Offline]" : ""}`;
      els.activeProvider.appendChild(opt);
    }
    els.activeProvider.value = state.config.active_provider;
    els.executionMode.value = state.config.execution_mode || "ask";
    els.workspaceDir.value = state.config.workspace_dir || "";
    populateProviderEditor(els.activeProvider.value);
    els.settingsDialog.showModal();
  }

  // Event Listeners
  els.activeProvider.addEventListener("change", (e) => populateProviderEditor(e.target.value));
  els.refreshOllamaBtn.addEventListener("click", refreshOllamaModels);
  els.openSettingsBtn.addEventListener("click", openSettings);
  els.closeSettingsBtn.addEventListener("click", () => els.settingsDialog.close());
  els.cancelSettingsBtn.addEventListener("click", () => els.settingsDialog.close());

  els.clearKeyBtn.addEventListener("click", async () => {
    const pid = els.activeProvider.value;
    state.config = await apiJson("/api/config", {
      method: "POST",
      body: JSON.stringify({ providers: { [pid]: { clear_api_key: true } } }),
    });
    populateProviderEditor(pid);
    updateProviderBadge();
  });

  els.settingsForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const pid = els.activeProvider.value;
    const payload = {
      active_provider: pid,
      execution_mode: els.executionMode.value,
      workspace_dir: els.workspaceDir.value.trim(),
      providers: {
        [pid]: {
          base_url: els.providerBaseUrl.value.trim(),
          model: els.providerModel.value.trim(),
        },
      },
    };
    const newKey = els.providerApiKey.value.trim();
    if (newKey) {
      payload.providers[pid].api_key = newKey;
    }
    state.config = await apiJson("/api/config", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    updateProviderBadge();
    els.settingsDialog.close();
  });

  els.newChatBtn.addEventListener("click", createNewChat);
  els.toggleSidebarBtn.addEventListener("click", () => {
    if (window.innerWidth <= 768) {
      els.shell.classList.toggle("mobile-sidebar-open");
    } else {
      els.shell.classList.toggle("sidebar-collapsed");
    }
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

  els.promptInput.addEventListener("input", () => {
    els.promptInput.style.height = "auto";
    els.promptInput.style.height = `${Math.min(180, els.promptInput.scrollHeight)}px`;
  });

  for (const btn of document.querySelectorAll(".quick-btn")) {
    btn.addEventListener("click", () => sendChat(btn.dataset.prompt || ""));
  }

  // Init
  Promise.all([loadConfig(), loadConversations(), loadHealth()]);
})();
