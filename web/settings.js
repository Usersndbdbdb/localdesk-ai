(() => {
  "use strict";

  const MODEL_SUGGESTIONS = {
    ollama: ["shuma-qwen3:8b", "qwen2.5:3b", "llama3.2:3b", "qwen2.5-coder:7b", "gemma3:4b", "phi4-mini"],
    llamacpp: ["local-model"],
    openai: ["gpt-4o-mini", "gpt-4.1-mini", "gpt-4o"],
    anthropic: ["claude-3-5-haiku-latest", "claude-sonnet-4-0"],
    gemini: ["gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.5-flash-lite"],
    openrouter: ["openai/gpt-4o-mini", "google/gemini-2.5-flash", "anthropic/claude-3.5-haiku"],
    custom: [],
  };

  const state = {
    config: null,
    draftProviders: {},
    currentEditorPid: null,
    revealedKeyFor: null,
    revealedKeyOriginal: "",
    apiKeyDirtyFor: null,
    ttsStatus: null,
    sttStatus: null,
    activeAudio: null,
    activeAudioUrl: null,
    ttsAbortCtrl: null,
    ttsReqSeq: 0,
    revealReqSeq: 0,
    testConnSeq: 0,
    ollamaSeq: 0,
    detectTtsSeq: 0,
    detectSttSeq: 0,
    testSttSeq: 0,
    logsSeq: 0,
    logsTimerId: 0,
    logsSearchTimer: 0,
    lastLogs: [],
    lastToastMsg: "",
  };

  const $ = (id) => document.getElementById(id);

  const els = {
    banner: $("settings-banner"),
    form: $("settings-form"),
    topSaveBtn: $("top-save-btn"),
    saveBtn: $("save-settings-btn"),
    saveStatus: $("save-status"),
    activeProvider: $("active-provider"),
    executionMode: $("execution-mode"),
    workspaceDir: $("workspace-dir"),
    providerEditorTitle: $("provider-editor-title"),
    providerModePill: $("provider-mode-pill"),
    providerActivePill: $("provider-active-pill"),
    providerBaseUrl: $("provider-base-url"),
    providerModel: $("provider-model"),
    modelSuggestions: $("model-suggestions"),
    apiKeyField: $("api-key-field"),
    providerApiKey: $("provider-api-key"),
    apiKeyStatus: $("api-key-status"),
    apiKeyHint: $("api-key-hint"),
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
    ttsAutoSpeak: $("tts-auto-speak"),
    detectTtsBtn: $("detect-tts-btn"),
    testTtsBtn: $("test-tts-btn"),
    testTtsStatus: $("test-tts-status"),
    ttsHint: $("tts-hint"),
    sttStatusPill: $("stt-status-pill"),
    sttEngine: $("stt-engine"),
    sttLanguage: $("stt-language"),
    sttBaseUrlField: $("stt-base-url-field"),
    sttBaseUrl: $("stt-base-url"),
    sttModelField: $("stt-model-field"),
    sttModel: $("stt-model"),
    sttModelSuggestions: $("stt-model-suggestions"),
    sttApiKeyField: $("stt-api-key-field"),
    sttApiKey: $("stt-api-key"),
    sttApiKeyStatus: $("stt-api-key-status"),
    sttAutoSend: $("stt-auto-send"),
    sttVadAutoStop: $("stt-vad-auto-stop"),
    sttSilenceField: $("stt-silence-field"),
    sttSilenceMs: $("stt-silence-ms"),
    sttSilenceVal: $("stt-silence-val"),
    sttSmartContinue: $("stt-smart-continue"),
    detectSttBtn: $("detect-stt-btn"),
    testSttBtn: $("test-stt-btn"),
    testSttStatus: $("test-stt-status"),
    sttHint: $("stt-hint"),
    settingTemp: $("setting-temperature"),
    settingMaxTokens: $("setting-max-tokens"),
    settingMaxSteps: $("setting-max-steps"),
    settingSysPrompt: $("setting-system-prompt"),
    checkOcrBtn: $("check-ocr-btn"),
    ocrStatus: $("ocr-status"),
    configPathHint: $("config-path-hint"),
    logsCountPill: $("logs-count-pill"),
    logsLevelFilter: $("logs-level-filter"),
    logsSourceFilter: $("logs-source-filter"),
    logsSearch: $("logs-search"),
    logsAutoRefresh: $("logs-auto-refresh"),
    logsRefreshBtn: $("logs-refresh-btn"),
    logsCopyBtn: $("logs-copy-btn"),
    logsDownloadBtn: $("logs-download-btn"),
    logsClearBtn: $("logs-clear-btn"),
    logsSummary: $("logs-summary"),
    logsViewer: $("logs-viewer"),
    logsPathHint: $("logs-path-hint"),
    toastRegion: $("toast-region"),
    liveAnnouncer: $("live-announcer"),
  };

  function showBanner(msg) {
    if (!msg) {
      els.banner.hidden = true;
      els.banner.textContent = "";
      return;
    }
    els.banner.textContent = msg;
    els.banner.hidden = false;
  }

  function showToast(message, kind = "ok", ttl = 3600) {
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
    closeBtn.addEventListener("click", () => toast.remove());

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
    els.liveAnnouncer.textContent = "";
    requestAnimationFrame(() => {
      els.liveAnnouncer.textContent = announce;
    });

    setTimeout(() => {
      if (toast.contains(document.activeElement)) return;
      toast.remove();
    }, ttl);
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

  function updateActiveNavLink(hash) {
    const target = hash && /^#(provider|tts|stt|advanced|logs)$/.test(hash) ? hash : "#provider";
    for (const link of document.querySelectorAll(".settings-nav-link")) {
      if (link.getAttribute("href") === target) {
        link.setAttribute("aria-current", "location");
      } else {
        link.removeAttribute("aria-current");
      }
    }
  }

  function stopSpeaking() {
    state.ttsReqSeq += 1;
    if (state.ttsAbortCtrl) {
      state.ttsAbortCtrl.abort();
      state.ttsAbortCtrl = null;
    }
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
  }

  function speakWithBrowser(text, voiceName, speed) {
    if (!("speechSynthesis" in window)) {
      els.testTtsStatus.textContent = "Browser speech synthesis is not supported in this browser.";
      els.testTtsStatus.className = "test-status err";
      return;
    }
    const utter = new SpeechSynthesisUtterance(text);
    utter.rate = Math.max(0.5, Math.min(2.0, Number(speed) || 1.0));
    if (voiceName) {
      const match = window.speechSynthesis.getVoices().find((v) => v.name === voiceName);
      if (match) utter.voice = match;
    }
    els.testTtsStatus.textContent = "Playing browser voice...";
    els.testTtsStatus.className = "test-status ok";
    utter.onend = () => {
      if (els.testTtsStatus.textContent === "Playing browser voice...") {
        els.testTtsStatus.textContent = "Browser voice test complete.";
      }
    };
    utter.onerror = (ev) => {
      els.testTtsStatus.textContent = `Browser voice error: ${ev.error || "playback failed"}`;
      els.testTtsStatus.className = "test-status err";
    };
    window.speechSynthesis.speak(utter);
  }

  async function playAudioBlob(blob, reqSeq) {
    if (reqSeq !== state.ttsReqSeq) return;
    const url = URL.createObjectURL(blob);
    const audio = new Audio(url);
    state.activeAudio = audio;
    state.activeAudioUrl = url;
    const cleanup = () => {
      if (state.activeAudioUrl === url) {
        URL.revokeObjectURL(url);
        state.activeAudioUrl = null;
      }
      if (state.activeAudio === audio) {
        state.activeAudio = null;
      }
    };
    audio.onended = () => {
      cleanup();
      if (reqSeq === state.ttsReqSeq) {
        els.testTtsStatus.textContent = "Voice test complete.";
        els.testTtsStatus.className = "test-status ok";
      }
    };
    audio.onerror = () => {
      cleanup();
      if (reqSeq === state.ttsReqSeq) {
        els.testTtsStatus.textContent = "Could not play returned audio clip.";
        els.testTtsStatus.className = "test-status err";
      }
    };
    try {
      await audio.play();
    } catch (err) {
      cleanup();
      throw err;
    }
  }

  function captureCurrentDraft(pid) {
    if (!pid || !state.config?.providers?.[pid]) return;
    const draft = {
      base_url: els.providerBaseUrl.value.trim(),
      model: els.providerModel.value.trim(),
    };
    const typedKey = els.providerApiKey.value.trim();
    const isUnmodifiedReveal =
      state.revealedKeyFor === pid &&
      state.apiKeyDirtyFor !== pid &&
      typedKey === state.revealedKeyOriginal;

    if (typedKey && !isUnmodifiedReveal) {
      draft.api_key = typedKey;
    } else if (!typedKey && state.apiKeyDirtyFor === pid) {
      delete draft.api_key;
    } else if (state.draftProviders[pid]?.api_key && !isUnmodifiedReveal && state.apiKeyDirtyFor !== pid) {
      draft.api_key = state.draftProviders[pid].api_key;
    }
    state.draftProviders[pid] = draft;
  }

  function renderProviderOptions() {
    els.activeProvider.replaceChildren();
    for (const [pid, p] of Object.entries(state.config.providers || {})) {
      const opt = document.createElement("option");
      opt.value = pid;
      const tags = [];
      if (p.offline) tags.push("Offline");
      else if (p.has_api_key) tags.push("Key saved");
      opt.textContent = `${p.label || pid}${tags.length ? ` (${tags.join(", ")})` : ""}`;
      els.activeProvider.appendChild(opt);
    }
  }

  function syncKeyToggleAccessibility() {
    const showing = els.providerApiKey.type === "text";
    els.toggleKeyVisBtn.textContent = showing ? "Hide" : "Show";
    els.toggleKeyVisBtn.setAttribute("aria-pressed", String(showing));
    els.toggleKeyVisBtn.setAttribute("aria-label", showing ? "Hide API key" : "Show API key");
  }

  function populateProviderEditor(pid) {
    const p = state.config?.providers?.[pid];
    if (!p) return;
    const draft = state.draftProviders[pid] || {};
    state.revealedKeyFor = null;
    state.revealedKeyOriginal = "";
    state.apiKeyDirtyFor = null;

    els.providerEditorTitle.textContent = p.label || pid;
    els.providerModePill.textContent = p.offline ? "Offline Local" : "Cloud API";
    els.providerActivePill.textContent = pid === state.config.active_provider ? "Saved Active" : "Draft Selection";
    els.providerBaseUrl.value = draft.base_url ?? p.base_url ?? "";
    els.providerModel.value = draft.model ?? p.model ?? "";

    els.modelSuggestions.replaceChildren();
    for (const m of MODEL_SUGGESTIONS[pid] || []) {
      const opt = document.createElement("option");
      opt.value = m;
      els.modelSuggestions.appendChild(opt);
    }

    const isOllama = pid === "ollama";
    els.apiKeyField.hidden = isOllama;
    els.providerApiKey.type = "password";
    els.providerApiKey.value = draft.api_key || "";
    syncKeyToggleAccessibility();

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
    const seq = ++state.ollamaSeq;
    const pid = state.currentEditorPid;
    els.ollamaList.textContent = "Checking local Ollama...";
    try {
      const data = await apiJson("/api/ollama/models");
      if (seq !== state.ollamaSeq || state.currentEditorPid !== pid) return;
      els.ollamaList.replaceChildren();
      if (!data.online) {
        els.ollamaList.textContent = "Ollama not running on 127.0.0.1:11434. Start Ollama first.";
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
      if (seq === state.ollamaSeq && state.currentEditorPid === pid) {
        els.ollamaList.textContent = "Could not reach Ollama.";
      }
    }
  }

  function updateTtsVoiceSuggestions(engine) {
    const frag = document.createDocumentFragment();
    let list = [];
    if (engine === "browser" && "speechSynthesis" in window) {
      list = window.speechSynthesis.getVoices().map((v) => v.name);
    } else if (engine === "piper_http") {
      list = state.ttsStatus?.piper_http?.voices || ["en_US-lessac-medium", "hi_IN-pratham-medium", "inaya"];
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
      piper_http:
        "Use Indus Pocket TTS (python indus_tts_server.py --model-dir \"...\" --digits en) or Piper (./setup-tts.sh --start or .\\setup-tts-windows.bat --start) on port 5000.",
      piper_cli: "Runs Piper directly per reply without keeping a background server running.",
      openai_compat: "Works offline with Kokoro-FastAPI (http://127.0.0.1:8880/v1) or cloud OpenAI (https://api.openai.com/v1).",
      gemini: "Uses Gemini 3.8 Flash-Lite TTS and automatically reuses your saved Gemini API key.",
    };
    els.ttsHint.textContent = hintMap[engine] || "";
    updateTtsVoiceSuggestions(engine);
  }

  function populateTtsEditor() {
    const tts = state.config?.tts || { engine: "browser", speed: 1.0, voice: "" };
    const engine = tts.engine || "browser";
    els.ttsEngine.value = engine;
    els.ttsSpeed.value = tts.speed ?? 1.0;
    els.ttsSpeedVal.textContent = `${Number(tts.speed ?? 1.0).toFixed(2).replace(/\.00$/, ".0")}×`;
    els.ttsVoice.value = tts.voice || "";
    els.ttsBaseUrl.value =
      tts.base_url ||
      (engine === "gemini"
        ? "https://generativelanguage.googleapis.com/v1beta"
        : engine === "openai_compat"
          ? "http://127.0.0.1:8880/v1"
          : "http://127.0.0.1:5000");
    els.ttsModel.value =
      tts.model ||
      (engine === "gemini" ? "gemini-3.8-flash-lite-tts" : engine === "openai_compat" ? "kokoro" : "en_US-lessac-medium");
    els.ttsAutoSpeak.checked = Boolean(tts.auto_speak);
    els.ttsApiKey.value = "";
    els.ttsApiKeyStatus.textContent = tts.has_api_key
      ? `(Saved: ${tts.api_key_masked})`
      : "(optional — reuses saved Gemini/OpenAI key)";
    els.testTtsStatus.textContent = "";
    els.testTtsStatus.className = "test-status";
    syncTtsFieldsForEngine(engine, false);
  }

  async function detectLocalTts(silent = false) {
    const seq = ++state.detectTtsSeq;
    if (!silent) {
      els.testTtsStatus.textContent = "Checking local TTS...";
      els.testTtsStatus.className = "test-status";
    }
    try {
      const data = await apiJson("/api/tts/status");
      if (seq !== state.detectTtsSeq) return;
      state.ttsStatus = data;
      const parts = [
        `Piper CLI: ${data.piper_cli?.installed ? "installed" : "not found"}`,
        `Piper/Indus HTTP (:5000): ${data.piper_http?.online ? "online" : "offline"}`,
        `Kokoro (:8880): ${data.kokoro_http?.online ? "online" : "offline"}`,
      ];
      if (!silent || data.piper_http?.online || data.kokoro_http?.online) {
        els.testTtsStatus.textContent = parts.join(" · ");
        const anyUp = data.piper_cli?.installed || data.piper_http?.online || data.kokoro_http?.online;
        els.testTtsStatus.className = `test-status ${anyUp ? "ok" : ""}`;
      }
      updateTtsVoiceSuggestions(els.ttsEngine.value);
    } catch (err) {
      if (!silent && seq === state.detectTtsSeq) {
        els.testTtsStatus.textContent = err.message;
        els.testTtsStatus.className = "test-status err";
      }
    }
  }

  function updateSttModelSuggestions(engine) {
    const frag = document.createDocumentFragment();
    let list = [];
    if (engine === "whisper_http") {
      list = state.sttStatus?.whisper_models || ["tiny.en", "base.en", "small.en", "tiny", "base", "small"];
    } else if (engine === "openai_compat") {
      list = ["gpt-4o-mini-transcribe", "whisper-1", "whisper-large-v3-turbo"];
    } else if (engine === "gemini") {
      list = state.sttStatus?.gemini_models || ["gemini-3.5-transcribe"];
    }
    for (const m of list) {
      const opt = document.createElement("option");
      opt.value = m;
      frag.appendChild(opt);
    }
    els.sttModelSuggestions.replaceChildren(frag);
  }

  function syncSttFieldsForEngine(engine, setDefaults = false) {
    const isBrowser = engine === "browser";
    const isWhisper = engine === "whisper_http";
    const isOpenAiCompat = engine === "openai_compat";
    const isGemini = engine === "gemini";

    els.sttBaseUrlField.hidden = isBrowser;
    els.sttModelField.hidden = isBrowser;
    els.sttApiKeyField.hidden = !(isOpenAiCompat || isGemini);

    const pillMap = {
      browser: "Browser (0 MB)",
      whisper_http: "Offline HTTP (:5001)",
      openai_compat: "OpenAI-Compat",
      gemini: "Cloud API",
    };
    els.sttStatusPill.textContent = pillMap[engine] || engine;

    if (setDefaults) {
      if (isWhisper) {
        els.sttBaseUrl.value = "http://127.0.0.1:5001/v1";
        els.sttModel.value = "base.en";
      } else if (isOpenAiCompat) {
        els.sttBaseUrl.value = "http://127.0.0.1:8080/v1";
        els.sttModel.value = "whisper-1";
      } else if (isGemini) {
        els.sttBaseUrl.value = "https://generativelanguage.googleapis.com/v1beta";
        els.sttModel.value = "gemini-3.5-transcribe";
      }
    }

    const hintMap = {
      browser: "Zero download — uses Web Speech API (Chrome/Edge). On Firefox/Linux or offline, choose Whisper HTTP Server (port 5001).",
      whisper_http:
        "Recommended offline (~145 MB base.en, CPU int8, Silero VAD): run ./setup-stt.sh --start (Linux) or .\\setup-stt-windows.bat --start (Windows PowerShell).",
      openai_compat: "Works with whisper.cpp server, Groq, or OpenAI /v1/audio/transcriptions (reuses saved OpenAI key for api.openai.com).",
      gemini: "Uses Gemini 3.5 Transcribe and automatically reuses your saved Gemini API key.",
    };
    els.sttHint.textContent = hintMap[engine] || "";
    updateSttModelSuggestions(engine);
  }

  function populateSttEditor() {
    const stt = state.config?.stt || { engine: "browser", language: "en", auto_send: false };
    const engine = stt.engine || "browser";
    els.sttEngine.value = engine;
    els.sttLanguage.value = stt.language || "en";
    els.sttBaseUrl.value =
      stt.base_url ||
      (engine === "gemini"
        ? "https://generativelanguage.googleapis.com/v1beta"
        : engine === "openai_compat"
          ? "http://127.0.0.1:8080/v1"
          : "http://127.0.0.1:5001/v1");
    els.sttModel.value =
      stt.model ||
      (engine === "gemini" ? "gemini-3.5-transcribe" : engine === "openai_compat" ? "whisper-1" : "base.en");
    els.sttAutoSend.checked = Boolean(stt.auto_send);
    const vadEnabled = stt.vad_auto_stop !== false;
    els.sttVadAutoStop.checked = vadEnabled;
    const silMs = Math.max(600, Math.min(4000, Number(stt.silence_ms) || 1500));
    els.sttSilenceMs.value = String(silMs);
    els.sttSilenceVal.textContent = `${(silMs / 1000).toFixed(1)}s`;
    els.sttSilenceField.hidden = !vadEnabled;
    els.sttSmartContinue.checked = stt.smart_continue !== false;
    els.sttApiKey.value = "";
    els.sttApiKeyStatus.textContent = stt.has_api_key
      ? `(Saved: ${stt.api_key_masked})`
      : "(optional — reuses saved Gemini/OpenAI key)";
    els.testSttStatus.textContent = "";
    els.testSttStatus.className = "test-status";
    syncSttFieldsForEngine(engine, false);
  }

  async function detectLocalStt(silent = false) {
    const seq = ++state.detectSttSeq;
    if (!silent) {
      els.testSttStatus.textContent = "Checking local STT...";
      els.testSttStatus.className = "test-status";
    }
    try {
      const data = await apiJson("/api/stt/status");
      if (seq !== state.detectSttSeq) return;
      state.sttStatus = data;
      const parts = [
        `Whisper venv: ${data.stt_venv?.installed ? "installed" : "not found"}`,
        `Whisper HTTP (:5001): ${data.whisper_http?.online ? "online" : "offline"}`,
        `Compat (:8080): ${data.openai_compat?.online ? "online" : "offline"}`,
      ];
      if (!silent || data.whisper_http?.online || data.openai_compat?.online) {
        els.testSttStatus.textContent = parts.join(" · ");
        const anyUp = data.stt_venv?.installed || data.whisper_http?.online || data.openai_compat?.online;
        els.testSttStatus.className = `test-status ${anyUp ? "ok" : ""}`;
      }
      updateSttModelSuggestions(els.sttEngine.value);
    } catch (err) {
      if (!silent && seq === state.detectSttSeq) {
        els.testSttStatus.textContent = err.message;
        els.testSttStatus.className = "test-status err";
      }
    }
  }

  async function loadAllSettings() {
    try {
      state.config = await apiJson("/api/config");
      showBanner("");
      renderProviderOptions();
      state.currentEditorPid = state.config.active_provider;
      els.activeProvider.value = state.currentEditorPid;
      els.executionMode.value = state.config.execution_mode || "ask";
      els.workspaceDir.value = state.config.workspace_dir || "";
      els.settingTemp.value = state.config.temperature ?? 0.3;
      els.settingMaxTokens.value = state.config.max_tokens ?? 2048;
      els.settingMaxSteps.value = state.config.max_steps ?? 8;
      els.settingSysPrompt.value = state.config.system_prompt || "";
      els.configPathHint.textContent = state.config.config_path
        ? `Settings & API keys saved locally in: ${state.config.config_path}`
        : "";
      populateProviderEditor(state.currentEditorPid);
      populateTtsEditor();
      populateSttEditor();
      detectLocalTts(true);
      detectLocalStt(true);
    } catch (err) {
      showBanner(`Could not load settings from LocalDesk AI backend: ${err.message}`);
    }
  }

  // Event Wiring
  els.activeProvider.addEventListener("change", (e) => {
    captureCurrentDraft(state.currentEditorPid);
    state.currentEditorPid = e.target.value;
    populateProviderEditor(state.currentEditorPid);
  });

  els.providerApiKey.addEventListener("input", () => {
    const pid = state.currentEditorPid;
    state.apiKeyDirtyFor = pid;
    const hasSaved = Boolean(state.config?.providers?.[pid]?.has_api_key);
    els.toggleKeyVisBtn.hidden = !hasSaved && !els.providerApiKey.value;
  });

  els.toggleKeyVisBtn.addEventListener("click", async () => {
    const pid = state.currentEditorPid;
    if (els.providerApiKey.type === "text") {
      els.providerApiKey.type = "password";
      syncKeyToggleAccessibility();
      return;
    }
    if (!els.providerApiKey.value && state.config?.providers?.[pid]?.has_api_key) {
      const seq = ++state.revealReqSeq;
      try {
        const res = await apiJson("/api/config/reveal", {
          method: "POST",
          body: JSON.stringify({ provider_id: pid }),
        });
        if (seq !== state.revealReqSeq || state.currentEditorPid !== pid) return;
        const keyVal = res.api_key || "";
        els.providerApiKey.value = keyVal;
        state.revealedKeyFor = pid;
        state.revealedKeyOriginal = keyVal;
        state.apiKeyDirtyFor = null;
      } catch (err) {
        if (seq === state.revealReqSeq && state.currentEditorPid === pid) {
          els.apiKeyHint.textContent = `Could not reveal key: ${err.message}`;
        }
        return;
      }
    }
    els.providerApiKey.type = "text";
    syncKeyToggleAccessibility();
  });

  els.clearKeyBtn.addEventListener("click", async () => {
    const pid = state.currentEditorPid;
    captureCurrentDraft(pid);
    try {
      state.config = await apiJson("/api/config", {
        method: "POST",
        body: JSON.stringify({ providers: { [pid]: { clear_api_key: true } } }),
      });
      if (state.draftProviders[pid]) delete state.draftProviders[pid].api_key;
      state.revealedKeyFor = null;
      state.revealedKeyOriginal = "";
      state.apiKeyDirtyFor = null;
      renderProviderOptions();
      els.activeProvider.value = pid;
      populateProviderEditor(pid);
      els.apiKeyHint.textContent = "Saved API key removed.";
      showToast("Saved API key removed.");
    } catch (err) {
      els.apiKeyHint.textContent = `Could not remove key: ${err.message}`;
    }
  });

  els.testConnBtn.addEventListener("click", async () => {
    const pid = state.currentEditorPid;
    const seq = ++state.testConnSeq;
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
      const isUnmodifiedReveal =
        state.revealedKeyFor === pid &&
        state.apiKeyDirtyFor !== pid &&
        typedKey === state.revealedKeyOriginal;
      if (typedKey && !isUnmodifiedReveal) payload.api_key = typedKey;
      const res = await apiJson("/api/config/test", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      if (seq !== state.testConnSeq || state.currentEditorPid !== pid) return;
      els.testConnStatus.textContent = res.message || (res.ok ? "Connected!" : "Failed.");
      els.testConnStatus.className = `test-status ${res.ok ? "ok" : "err"}`;
    } catch (err) {
      if (seq === state.testConnSeq && state.currentEditorPid === pid) {
        els.testConnStatus.textContent = err.message;
        els.testConnStatus.className = "test-status err";
      }
    } finally {
      if (seq === state.testConnSeq) els.testConnBtn.disabled = false;
    }
  });

  els.refreshOllamaBtn.addEventListener("click", refreshOllamaModels);

  els.ttsEngine.addEventListener("change", (e) => {
    syncTtsFieldsForEngine(e.target.value, true);
  });
  els.ttsSpeed.addEventListener("input", () => {
    els.ttsSpeedVal.textContent = `${Number(els.ttsSpeed.value).toFixed(2).replace(/\.00$/, ".0")}×`;
  });
  els.detectTtsBtn.addEventListener("click", () => detectLocalTts(false));

  els.testTtsBtn.addEventListener("click", async () => {
    stopSpeaking();
    const reqSeq = ++state.ttsReqSeq;
    const engine = els.ttsEngine.value;
    const speed = Number(els.ttsSpeed.value || 1.0);
    const voice = els.ttsVoice.value.trim();
    const sample = "Hello from LocalDesk AI! Your voice model is ready.";
    if (engine === "browser") {
      speakWithBrowser(sample, voice, speed);
      return;
    }
    const ctrl = new AbortController();
    state.ttsAbortCtrl = ctrl;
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
        signal: ctrl.signal,
        body: JSON.stringify(payload),
      });
      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(errData.error || `HTTP ${res.status}`);
      }
      const blob = await res.blob();
      if (reqSeq !== state.ttsReqSeq) return;
      els.testTtsStatus.textContent = "Playing test audio...";
      els.testTtsStatus.className = "test-status ok";
      await playAudioBlob(blob, reqSeq);
    } catch (err) {
      if (err.name === "AbortError" || reqSeq !== state.ttsReqSeq) return;
      els.testTtsStatus.textContent = err.message;
      els.testTtsStatus.className = "test-status err";
    } finally {
      if (state.ttsAbortCtrl === ctrl) state.ttsAbortCtrl = null;
      els.testTtsBtn.disabled = false;
    }
  });

  els.sttEngine.addEventListener("change", (e) => {
    syncSttFieldsForEngine(e.target.value, true);
  });
  els.sttVadAutoStop.addEventListener("change", () => {
    els.sttSilenceField.hidden = !els.sttVadAutoStop.checked;
  });
  els.sttSilenceMs.addEventListener("input", () => {
    const ms = Number(els.sttSilenceMs.value) || 1500;
    els.sttSilenceVal.textContent = `${(ms / 1000).toFixed(1)}s`;
  });
  els.detectSttBtn.addEventListener("click", () => detectLocalStt(false));
  els.checkOcrBtn.addEventListener("click", async () => {
    els.checkOcrBtn.disabled = true;
    els.ocrStatus.textContent = "Checking OCR...";
    els.ocrStatus.className = "test-status";
    try {
      const data = await apiJson("/api/ocr/status");
      els.ocrStatus.textContent = data.hint || (data.ready ? "Screen OCR ready." : "Screen OCR unavailable.");
      els.ocrStatus.className = `test-status ${data.ready ? "ok" : "err"}`;
    } catch (err) {
      els.ocrStatus.textContent = err.message;
      els.ocrStatus.className = "test-status err";
    } finally {
      els.checkOcrBtn.disabled = false;
    }
  });
  els.testSttBtn.addEventListener("click", async () => {
    const seq = ++state.testSttSeq;
    els.testSttBtn.disabled = true;
    els.testSttStatus.textContent = "Testing STT...";
    els.testSttStatus.className = "test-status";
    try {
      const payload = {
        engine: els.sttEngine.value,
        language: els.sttLanguage.value.trim(),
        base_url: els.sttBaseUrl.value.trim(),
        model: els.sttModel.value.trim(),
      };
      const typedKey = els.sttApiKey.value.trim();
      if (typedKey) payload.api_key = typedKey;
      const res = await apiJson("/api/stt/test", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      if (seq !== state.testSttSeq) return;
      els.testSttStatus.textContent = res.message || (res.ok ? "Ready!" : "Not ready.");
      els.testSttStatus.className = `test-status ${res.ok ? "ok" : "err"}`;
    } catch (err) {
      if (seq === state.testSttSeq) {
        els.testSttStatus.textContent = err.message;
        els.testSttStatus.className = "test-status err";
      }
    } finally {
      if (seq === state.testSttSeq) els.testSttBtn.disabled = false;
    }
  });

  els.form.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!state.config) return;
    captureCurrentDraft(state.currentEditorPid);

    const ttsPayload = {
      engine: els.ttsEngine.value,
      auto_speak: Boolean(els.ttsAutoSpeak.checked),
      speed: Number(els.ttsSpeed.value || 1.0),
      voice: els.ttsVoice.value.trim(),
      base_url: els.ttsBaseUrl.value.trim(),
      model: els.ttsModel.value.trim(),
    };
    const newTtsKey = els.ttsApiKey.value.trim();
    if (newTtsKey) ttsPayload.api_key = newTtsKey;

    const sttPayload = {
      engine: els.sttEngine.value,
      language: els.sttLanguage.value.trim() || "en",
      auto_send: Boolean(els.sttAutoSend.checked),
      vad_auto_stop: Boolean(els.sttVadAutoStop.checked),
      silence_ms: Number(els.sttSilenceMs.value) || 1500,
      smart_continue: Boolean(els.sttSmartContinue.checked),
      base_url: els.sttBaseUrl.value.trim(),
      model: els.sttModel.value.trim(),
    };
    const newSttKey = els.sttApiKey.value.trim();
    if (newSttKey) sttPayload.api_key = newSttKey;

    const payload = {
      active_provider: state.currentEditorPid,
      execution_mode: els.executionMode.value,
      workspace_dir: els.workspaceDir.value.trim(),
      temperature: els.settingTemp.value === "" ? 0.3 : Number(els.settingTemp.value),
      max_tokens: Number(els.settingMaxTokens.value || 2048),
      max_steps: Number(els.settingMaxSteps.value || 8),
      system_prompt: els.settingSysPrompt.value,
      providers: {},
      tts: ttsPayload,
      stt: sttPayload,
    };
    for (const [pid, draft] of Object.entries(state.draftProviders)) {
      payload.providers[pid] = { ...draft };
    }

    els.saveBtn.disabled = true;
    els.topSaveBtn.disabled = true;
    els.saveStatus.textContent = "Saving...";
    els.saveStatus.className = "test-status";
    try {
      state.config = await apiJson("/api/config", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      state.draftProviders = {};
      state.revealedKeyFor = null;
      state.revealedKeyOriginal = "";
      state.apiKeyDirtyFor = null;
      renderProviderOptions();
      els.activeProvider.value = state.currentEditorPid;
      populateProviderEditor(state.currentEditorPid);
      populateTtsEditor();
      populateSttEditor();
      els.saveStatus.textContent = "Saved!";
      els.saveStatus.className = "test-status ok";
      showToast("Settings, API keys, TTS & STT saved.");
      loadLogs();
    } catch (err) {
      els.saveStatus.textContent = `Save failed: ${err.message}`;
      els.saveStatus.className = "test-status err";
      showToast(`Save failed: ${err.message}`, "err");
    } finally {
      els.saveBtn.disabled = false;
      els.topSaveBtn.disabled = false;
    }
  });

  // Logs Viewer (/settings#logs)
  function formatLogTime(tsSec) {
    const d = new Date((Number(tsSec) || 0) * 1000);
    if (Number.isNaN(d.getTime())) return "";
    return d.toLocaleTimeString([], { hour12: false, hour: "2-digit", minute: "2-digit", second: "2-digit" });
  }

  function formatLogsAsText(entries) {
    return entries
      .slice()
      .reverse()
      .map((e) => {
        const d = new Date((Number(e.ts) || 0) * 1000);
        const stamp = Number.isNaN(d.getTime()) ? "" : d.toISOString().replace("T", " ").slice(0, 19);
        const lv = String(e.level || "INFO").padEnd(5, " ");
        const src = String(e.source || "app");
        const det = e.details ? ` | ${e.details}` : "";
        return `[${stamp}] ${lv} [${src}] ${e.message || ""}${det}`;
      })
      .join("\n");
  }

  function getLogFilterParams() {
    const qs = new URLSearchParams();
    if (els.logsLevelFilter?.value) qs.set("level", els.logsLevelFilter.value);
    if (els.logsSourceFilter?.value) qs.set("source", els.logsSourceFilter.value);
    if (els.logsSearch?.value.trim()) qs.set("q", els.logsSearch.value.trim());
    qs.set("limit", "200");
    return qs;
  }

  function renderLogs(data) {
    const entries = Array.isArray(data?.logs) ? data.logs : [];
    state.lastLogs = entries;
    const total = Number(data?.total || 0);
    const counts = data?.counts || {};
    if (els.logsCountPill) {
      els.logsCountPill.textContent = `${total} entr${total === 1 ? "y" : "ies"}`;
    }
    if (els.logsSummary) {
      const parts = [
        `Showing ${entries.length} of ${total}`,
        `ERROR: ${counts.ERROR || 0}`,
        `WARN: ${counts.WARN || 0}`,
        `INFO: ${counts.INFO || 0}`,
      ];
      els.logsSummary.textContent = parts.join(" · ");
    }
    if (els.logsPathHint && data?.log_path) {
      els.logsPathHint.textContent = `Log file: ${data.log_path} (rotates at 1 MB; secrets redacted automatically)`;
    }
    if (!els.logsViewer) return;

    const openIds = new Set();
    els.logsViewer.querySelectorAll("details.log-details[open]").forEach((el) => {
      if (el.dataset.logId) openIds.add(el.dataset.logId);
    });

    if (entries.length === 0) {
      const empty = document.createElement("div");
      empty.className = "logs-empty";
      empty.textContent = total === 0 ? "No log entries recorded yet." : "No log entries match the current filters.";
      els.logsViewer.replaceChildren(empty);
      return;
    }

    const frag = document.createDocumentFragment();
    for (const e of entries) {
      const lv = String(e.level || "INFO").toUpperCase();
      const row = document.createElement("div");
      row.className = `log-row ${lv.toLowerCase()}`;

      const head = document.createElement("div");
      head.className = "log-head";

      const timeEl = document.createElement("span");
      timeEl.className = "log-time";
      timeEl.textContent = formatLogTime(e.ts);

      const lvEl = document.createElement("span");
      lvEl.className = `log-level ${lv}`;
      lvEl.textContent = lv;

      const srcEl = document.createElement("span");
      srcEl.className = "log-source";
      srcEl.textContent = String(e.source || "app");

      const msgEl = document.createElement("span");
      msgEl.className = "log-msg";
      msgEl.textContent = String(e.message || "");

      head.append(timeEl, lvEl, srcEl, msgEl);
      row.appendChild(head);

      if (e.details) {
        const det = document.createElement("details");
        det.className = "log-details";
        const lid = String(e.id || `${e.ts}-${e.source}`);
        det.dataset.logId = lid;
        if (openIds.has(lid)) det.open = true;
        const sum = document.createElement("summary");
        sum.textContent = "Details";
        const pre = document.createElement("pre");
        pre.textContent = String(e.details);
        det.append(sum, pre);
        row.appendChild(det);
      }

      frag.appendChild(row);
    }
    els.logsViewer.replaceChildren(frag);
  }

  async function loadLogs(silent = false) {
    if (!els.logsViewer) return;
    const seq = ++state.logsSeq;
    try {
      const qs = getLogFilterParams();
      const data = await apiJson(`/api/logs?${qs.toString()}`);
      if (seq !== state.logsSeq) return;
      renderLogs(data);
    } catch (err) {
      if (!silent && seq === state.logsSeq && els.logsSummary) {
        els.logsSummary.textContent = `Could not load logs: ${err.message}`;
      }
    }
  }

  function stopLogsPolling() {
    if (state.logsTimerId) {
      clearInterval(state.logsTimerId);
      state.logsTimerId = 0;
    }
  }

  function syncLogsPolling() {
    stopLogsPolling();
    if (!els.logsAutoRefresh?.checked || document.hidden) return;
    state.logsTimerId = setInterval(() => {
      if (!document.hidden) loadLogs(true);
    }, 5000);
  }

  els.logsLevelFilter?.addEventListener("change", () => loadLogs(false));
  els.logsSourceFilter?.addEventListener("change", () => loadLogs(false));
  els.logsSearch?.addEventListener("input", () => {
    clearTimeout(state.logsSearchTimer);
    state.logsSearchTimer = setTimeout(() => loadLogs(false), 180);
  });
  els.logsAutoRefresh?.addEventListener("change", syncLogsPolling);
  els.logsRefreshBtn?.addEventListener("click", () => loadLogs(false));
  els.logsCopyBtn?.addEventListener("click", async () => {
    const txt = formatLogsAsText(state.lastLogs || []);
    if (!txt) {
      showToast("No logs to copy.", "err");
      return;
    }
    try {
      await navigator.clipboard.writeText(txt);
      showToast("Copied logs to clipboard.");
    } catch {
      const ta = document.createElement("textarea");
      ta.value = txt;
      ta.style.cssText = "position:fixed;opacity:0";
      document.body.appendChild(ta);
      ta.select();
      try {
        document.execCommand("copy");
        showToast("Copied logs to clipboard.");
      } catch {
        showToast("Copy failed.", "err");
      } finally {
        ta.remove();
      }
    }
  });
  els.logsDownloadBtn?.addEventListener("click", () => {
    const qs = getLogFilterParams();
    const link = document.createElement("a");
    link.href = `/api/logs/download?${qs.toString()}`;
    link.download = "localdesk.log";
    document.body.appendChild(link);
    link.click();
    link.remove();
  });
  els.logsClearBtn?.addEventListener("click", async () => {
    if (!els.logsClearBtn) return;
    els.logsClearBtn.disabled = true;
    try {
      await apiJson("/api/logs", { method: "DELETE" });
      await loadLogs(false);
      showToast("Logs cleared.");
    } catch (err) {
      showToast(`Could not clear logs: ${err.message}`, "err");
    } finally {
      els.logsClearBtn.disabled = false;
    }
  });

  document.addEventListener("visibilitychange", syncLogsPolling);

  for (const link of document.querySelectorAll(".settings-nav-link")) {
    link.addEventListener("click", () => updateActiveNavLink(link.getAttribute("href")));
  }
  window.addEventListener("hashchange", () => updateActiveNavLink(location.hash));
  window.addEventListener("pagehide", () => {
    stopSpeaking();
    stopLogsPolling();
  });

  if ("speechSynthesis" in window) {
    window.speechSynthesis.addEventListener?.("voiceschanged", () => {
      if (els.ttsEngine.value === "browser") updateTtsVoiceSuggestions("browser");
    });
  }

  updateActiveNavLink(location.hash);
  loadAllSettings().then(() => {
    loadLogs(true);
    syncLogsPolling();
    if (location.hash) {
      document.querySelector(location.hash)?.scrollIntoView?.({ behavior: "auto" });
    }
  });
})();
