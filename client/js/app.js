// LiteAgent Web Workspace — Modular UI Controller (zero mock data, real SSE & APIs).
import { api } from "./api.js";
import { apiUrl } from "./config.js";
import { icon } from "./icons.js";
import { escapeHtml, renderMarkdown } from "./markdown.js";
import { createPermissionsPanel } from "./permissions.js";
import { createNotificationCenter } from "./notifications.js";
import { createDeveloperProfileWidget } from "./profile.js";
import { createVoiceAssistant } from "./voice.js";
import { createVoiceOverlay } from "./voice_overlay.js";

const STORAGE = {
  token: "liteagent_token",
  theme: "liteagent_theme",
  sidebarCollapsed: "liteagent_sidebar_collapsed",
  modelOverride: "liteagent_model_override",
  sysPrompt: "liteagent_system_prompt",
  temperature: "liteagent_temperature",
  maxSteps: "liteagent_max_steps",
  pinsPrefix: "liteagent_pins_",
};

const QUICK_PROMPTS = [
  {
    icon: "cpu",
    title: "PC System Status",
    desc: "Inspect live CPU, RAM, disk, and battery",
    prompt: "Get my PC system status",
  },
  {
    icon: "folder",
    title: "Workspace Files",
    desc: "Browse files inside your allowed workspace",
    prompt: "List files in my workspace",
  },
  {
    icon: "layout",
    title: "Open Windows",
    desc: "Check active desktop applications",
    prompt: "List open desktop windows",
  },
  {
    icon: "book",
    title: "Search Knowledge",
    desc: "Query your local RAG document store",
    prompt: "Search my knowledge base for LiteAgent architecture",
  },
  {
    icon: "globe",
    title: "Open YouTube",
    desc: "Launch YouTube in desktop app or browser",
    prompt: "Open YouTube",
  },
  {
    icon: "terminal",
    title: "Quick Automation",
    desc: "Write a clean Python helper script",
    prompt: "Write a concise Python script to find duplicate files by SHA-256 hash",
  },
];

const state = {
  token: localStorage.getItem(STORAGE.token) || "",
  themePref: localStorage.getItem(STORAGE.theme) || "dark",
  sidebarCollapsed: localStorage.getItem(STORAGE.sidebarCollapsed) === "1",
  modelOverride: localStorage.getItem(STORAGE.modelOverride) || "",
  systemPrompt: localStorage.getItem(STORAGE.sysPrompt) || "",
  temperature: Number(localStorage.getItem(STORAGE.temperature) || "0.2"),
  maxSteps: Number(localStorage.getItem(STORAGE.maxSteps) || "10"),

  identity: null,
  health: null,
  models: [],
  tools: [],
  sessions: [],
  searchQuery: "",
  sessionId: null,
  pinnedIds: new Set(),

  streaming: false,
  taskRunId: null,
  abortCtrl: null,
  emergencyStopped: false,
  attachments: [], // [{ name, dataUrl, b64 }]
  resolvedApprovals: new Set(),
  approvalTimers: new Map(),
};

// DOM References
const $ = (id) => document.getElementById(id);
const els = {
  app: $("app"),
  sidebar: $("sidebar"),
  sidebarBackdrop: $("sidebar-backdrop"),
  sidebarCollapseBtn: $("sidebar-collapse-btn"),
  sidebarToggleBtn: $("sidebar-toggle-btn"),
  newChatBtn: $("new-chat-btn"),
  brandHome: $("brand-home"),
  searchInput: $("session-search"),
  searchClear: $("search-clear"),
  sessionsScroll: $("sessions-scroll"),
  settingsBtn: $("settings-btn"),
  sidebarAuthPill: $("sidebar-auth-pill"),
  themeQuickBtn: $("theme-quick-btn"),
  adminNavLink: $("admin-nav-link"),

  modelBtn: $("model-btn"),
  modelDot: $("model-dot"),
  modelLabel: $("model-label"),
  mcpBtn: $("mcp-btn"),
  mcpDot: $("mcp-dot"),
  mcpLabel: $("mcp-label"),
  sessionsBtn: $("sessions-btn"),
  controlBtn: $("control-btn"),
  estopBtn: $("estop-btn"),
  estopBanner: $("estop-banner"),
  estopBannerReset: $("estop-banner-reset"),

  chatScroll: $("chat-scroll"),
  chat: $("chat"),
  scrollBottomBtn: $("scroll-bottom-btn"),

  composerForm: $("composer-form"),
  attachStrip: $("attach-strip"),
  fileInput: $("file-input"),
  attachBtn: $("attach-btn"),
  composerModelChip: $("composer-model-chip"),
  composerModelName: $("composer-model-name"),
  prompt: $("prompt"),
  stopBtn: $("stop-btn"),
  sendBtn: $("send-btn"),
  composerFootnote: $("composer-footnote"),

  modelPopover: $("model-popover"),
  mcpPopover: $("mcp-popover"),

  controlBackdrop: $("control-backdrop"),
  controlDrawer: $("control-drawer"),
  controlBody: $("control-body"),
  controlRefreshBtn: $("control-refresh-btn"),
  controlCloseBtn: $("control-close-btn"),

  settingsModal: $("settings-modal"),
  settingsModalBox: $("settings-modal-box"),
  settingsTabGeneral: $("settings-tab-general"),
  settingsTabPermissions: $("settings-tab-permissions"),
  settingsTabVoice: $("settings-tab-voice"),
  settingsTabNotifications: $("settings-tab-notifications"),
  permPanelRoot: $("perm-panel-root"),
  voicePanelRoot: $("voice-panel-root"),
  voiceMicBtn: $("voice-mic-btn"),
  voiceStatePill: $("voice-state-pill"),
  settingsCloseBtn: $("settings-close-btn"),
  settingsDoneBtn: $("settings-done-btn"),
  themeSegment: $("theme-segment"),
  tokenIdentityBadge: $("token-identity-badge"),
  settingsTokenInput: $("settings-token-input"),
  settingsTokenSave: $("settings-token-save"),
  settingsGenToken: $("settings-gen-token"),
  settingsTokenClear: $("settings-token-clear"),
  settingsSysPrompt: $("settings-sys-prompt"),
  settingsTemp: $("settings-temp"),
  tempVal: $("temp-val"),
  settingsSteps: $("settings-steps"),
  stepsVal: $("steps-val"),
  settingsMetricsWrap: $("settings-metrics-wrap"),
  settingsMetrics: $("settings-metrics"),
  metricsRss: $("metrics-rss"),

  tokenModal: $("token-modal"),
  tokXBtn: $("tok-x-btn"),
  genTokenVal: $("gen-token-val"),
  tokCopyBtn: $("tok-copy-btn"),
  tokUseBtn: $("tok-use-btn"),
  tokCloseBtn: $("tok-close-btn"),

  toastStack: $("toast-stack"),
};

// ==================== HELPERS ====================
function hydrateIcons(root = document) {
  root.querySelectorAll("[data-icon]").forEach((el) => {
    const name = el.dataset.icon;
    const cls = el.dataset.iconCls || "";
    el.innerHTML = icon(name, cls);
  });
}

function toast(message, kind = "info") {
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  const ic = kind === "ok" ? "check" : kind === "err" ? "alertCircle" : "spark";
  el.innerHTML = `${icon(ic, "icon-sm")}<span>${escapeHtml(message)}</span>`;
  els.toastStack.appendChild(el);
  setTimeout(() => {
    el.style.opacity = "0";
    el.style.transform = "translateY(4px)";
    el.style.transition = "all 180ms ease";
    setTimeout(() => el.remove(), 200);
  }, 2800);
}

function copyText(text, triggerBtn = null) {
  const onDone = () => {
    if (triggerBtn) {
      const prev = triggerBtn.innerHTML;
      triggerBtn.innerHTML = `${icon("check", "icon-sm")}<span>Copied</span>`;
      setTimeout(() => { triggerBtn.innerHTML = prev; }, 1400);
    } else {
      toast("Copied to clipboard", "ok");
    }
  };
  if (navigator.clipboard?.writeText) {
    navigator.clipboard.writeText(text).then(onDone).catch(() => fallbackCopy(text, onDone));
  } else {
    fallbackCopy(text, onDone);
  }
}

function fallbackCopy(text, cb) {
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.style.position = "fixed";
  ta.style.opacity = "0";
  document.body.appendChild(ta);
  ta.select();
  try { document.execCommand("copy"); } catch {}
  ta.remove();
  cb();
}

function formatTime(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

function formatDuration(ms) {
  if (ms === null || ms === undefined) return "";
  if (ms < 1000) return `${Math.round(ms)}ms`;
  return `${(ms / 1000).toFixed(ms < 10000 ? 1 : 0)}s`;
}

function isNearBottom() {
  return els.chatScroll.scrollHeight - els.chatScroll.scrollTop - els.chatScroll.clientHeight < 120;
}

function scrollToBottom(force = false) {
  if (force || isNearBottom()) {
    els.chatScroll.scrollTop = els.chatScroll.scrollHeight;
  }
  updateScrollFab();
}

function updateScrollFab() {
  const show = !isNearBottom() && els.chat.querySelector(".msg-group");
  els.scrollBottomBtn.classList.toggle("hidden", !show);
}

function getActiveModelName() {
  return state.modelOverride || state.health?.active_model || "local";
}

function updateModelDisplay() {
  const name = getActiveModelName();
  els.modelLabel.textContent = name;
  els.composerModelName.textContent = name;
  const reachable = state.health ? state.health.llm_reachable !== false : null;
  els.modelDot.className = "status-dot " + (reachable === true ? "ok" : reachable === false ? "warn" : "");
}

function classifyToolAction(toolName) {
  const n = String(toolName || "").toLowerCase();
  if (/^(browser_|web_|http_|fetch_)/.test(n) || n.includes("search_web")) {
    return { label: "Searching the web", icon: "globe" };
  }
  if (/^(pc_|screen_|shell_|run_|exec_|mouse_|key_|window_|app_|terminal)/.test(n)) {
    return { label: "Executing computer actions", icon: "terminal" };
  }
  if (/^(rag_|memory_|kb_)/.test(n)) {
    return { label: "Searching knowledge", icon: "book" };
  }
  if (/^(mobile_|device_|adb_)/.test(n)) {
    return { label: "Controlling device", icon: "smartphone" };
  }
  return { label: "Calling MCP tools", icon: "wrench" };
}

function pinsKey() {
  const uid = state.identity?.user_id || "anon";
  return `${STORAGE.pinsPrefix}${uid}`;
}

function loadPins() {
  try {
    const raw = JSON.parse(localStorage.getItem(pinsKey()) || "[]");
    state.pinnedIds = new Set(Array.isArray(raw) ? raw : []);
  } catch {
    state.pinnedIds = new Set();
  }
}

function savePins() {
  try {
    localStorage.setItem(pinsKey(), JSON.stringify([...state.pinnedIds]));
  } catch {}
}

// ==================== THEME ====================
function resolveTheme(pref) {
  if (pref === "system") {
    return window.matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
  }
  return pref === "light" ? "light" : "dark";
}

function applyTheme(pref) {
  state.themePref = pref;
  localStorage.setItem(STORAGE.theme, pref);
  const resolved = resolveTheme(pref);
  document.documentElement.setAttribute("data-theme", resolved);
  const metaTheme = document.querySelector('meta[name="theme-color"]');
  if (metaTheme) metaTheme.setAttribute("content", resolved === "light" ? "#f7f8fa" : "#0c1017");
  els.themeQuickBtn.innerHTML = icon(resolved === "light" ? "moon" : "sun");
  els.themeSegment.querySelectorAll("button").forEach((b) => {
    b.classList.toggle("active", b.dataset.themePref === pref);
  });
}

// ==================== SIDEBAR ====================
function isMobileViewport() {
  return window.matchMedia("(max-width: 820px)").matches;
}

function applySidebarState() {
  if (isMobileViewport()) {
    els.app.classList.remove("sidebar-collapsed");
  } else {
    els.app.classList.toggle("sidebar-collapsed", state.sidebarCollapsed);
    els.app.classList.remove("sidebar-mobile-open");
    els.sidebarBackdrop.classList.remove("visible");
  }
}

function toggleSidebar() {
  if (isMobileViewport()) {
    const open = els.app.classList.toggle("sidebar-mobile-open");
    els.sidebarBackdrop.classList.toggle("visible", open);
  } else {
    state.sidebarCollapsed = !state.sidebarCollapsed;
    localStorage.setItem(STORAGE.sidebarCollapsed, state.sidebarCollapsed ? "1" : "0");
    els.app.classList.toggle("sidebar-collapsed", state.sidebarCollapsed);
  }
}

function closeMobileSidebar() {
  els.app.classList.remove("sidebar-mobile-open");
  els.sidebarBackdrop.classList.remove("visible");
}

// ==================== SESSIONS (GROUPED + PIN + RENAME + DELETE) ====================
function bucketLabel(iso) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "Older";
  const now = new Date();
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const t = d.getTime();
  if (t >= startOfToday) return "Today";
  if (t >= startOfToday - 86400000) return "Yesterday";
  if (t >= startOfToday - 7 * 86400000) return "Previous 7 Days";
  return "Older";
}

function renderSessions() {
  const q = state.searchQuery.trim().toLowerCase();
  const filtered = q
    ? state.sessions.filter((s) => (s.title || "").toLowerCase().includes(q))
    : state.sessions;

  els.searchClear.classList.toggle("hidden", !q);

  if (!state.token) {
    els.sessionsScroll.innerHTML =
      `<div class="sess-empty">Generate or paste a personal token in Settings to save and sync your conversations.</div>`;
    return;
  }
  if (!filtered.length) {
    els.sessionsScroll.innerHTML = `<div class="sess-empty">${q ? "No matching conversations." : "No conversations yet.<br/>Start a new chat above."}</div>`;
    return;
  }

  const order = ["Pinned", "Today", "Yesterday", "Previous 7 Days", "Older"];
  const groups = new Map(order.map((k) => [k, []]));
  for (const s of filtered) {
    const key = state.pinnedIds.has(s.id) ? "Pinned" : bucketLabel(s.updated_at || s.created_at);
    groups.get(key).push(s);
  }

  els.sessionsScroll.innerHTML = "";
  for (const label of order) {
    const items = groups.get(label);
    if (!items.length) continue;
    const section = document.createElement("div");
    section.innerHTML = `<div class="sess-group-label">${escapeHtml(label)}</div><div class="sess-list"></div>`;
    const list = section.querySelector(".sess-list");

    for (const s of items) {
      const pinned = state.pinnedIds.has(s.id);
      const row = document.createElement("div");
      row.className = `sess-item ${s.id === state.sessionId ? "active" : ""}`;
      row.dataset.id = s.id;
      row.innerHTML = `
        ${pinned ? `<span class="sess-pin-dot">${icon("pin", "icon-sm")}</span>` : ""}
        <span class="sess-title" title="${escapeHtml(s.title)}">${escapeHtml(s.title)}</span>
        <div class="sess-actions">
          <button type="button" class="sess-action-btn" data-act="pin" title="${pinned ? "Unpin" : "Pin"}" aria-label="${pinned ? "Unpin" : "Pin"}">${icon("pin", "icon-sm")}</button>
          <button type="button" class="sess-action-btn" data-act="rename" title="Rename" aria-label="Rename">${icon("pencil", "icon-sm")}</button>
          <button type="button" class="sess-action-btn danger" data-act="delete" title="Delete" aria-label="Delete">${icon("trash", "icon-sm")}</button>
        </div>`;

      row.addEventListener("click", (e) => {
        if (e.target.closest(".sess-actions") || e.target.closest(".sess-rename-input")) return;
        selectSession(s.id);
      });

      row.querySelector('[data-act="pin"]').addEventListener("click", (e) => {
        e.stopPropagation();
        if (state.pinnedIds.has(s.id)) state.pinnedIds.delete(s.id);
        else state.pinnedIds.add(s.id);
        savePins();
        renderSessions();
      });

      row.querySelector('[data-act="rename"]').addEventListener("click", (e) => {
        e.stopPropagation();
        startInlineRename(row, s);
      });

      row.querySelector('[data-act="delete"]').addEventListener("click", async (e) => {
        e.stopPropagation();
        if (!confirm(`Delete "${s.title}"? This removes all messages in this chat.`)) return;
        try {
          await api.deleteSession(state.token, s.id);
          state.pinnedIds.delete(s.id);
          savePins();
          if (state.sessionId === s.id) {
            state.sessionId = null;
            renderWelcome();
          }
          toast("Conversation deleted", "ok");
          await refreshSessions();
        } catch (err) {
          toast(`Delete failed: ${err.message}`, "err");
        }
      });

      list.appendChild(row);
    }
    els.sessionsScroll.appendChild(section);
  }
}

function startInlineRename(row, session) {
  const titleEl = row.querySelector(".sess-title");
  if (!titleEl) return;
  const input = document.createElement("input");
  input.type = "text";
  input.className = "sess-rename-input";
  input.value = session.title || "";
  input.maxLength = 200;
  titleEl.replaceWith(input);
  input.focus();
  input.select();

  let committed = false;
  const finish = async (save) => {
    if (committed) return;
    committed = true;
    const next = input.value.trim();
    if (save && next && next !== session.title) {
      try {
        const updated = await api.updateSession(state.token, session.id, { title: next });
        session.title = updated.title;
        toast("Renamed conversation", "ok");
      } catch (err) {
        toast(`Rename failed: ${err.message}`, "err");
      }
    }
    renderSessions();
  };

  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); finish(true); }
    else if (e.key === "Escape") { e.preventDefault(); finish(false); }
  });
  input.addEventListener("blur", () => finish(true));
}

async function refreshSessions() {
  if (!state.token) {
    state.sessions = [];
    renderSessions();
    return;
  }
  try {
    state.sessions = await api.listSessions(state.token);
    renderSessions();
  } catch (err) {
    if (err.status === 401) {
      state.identity = null;
      updateAuthUI();
    }
    renderSessions();
  }
}

// ==================== WELCOME SCREEN (HOME PAGE) ====================
function renderWelcome() {
  const needsToken = !state.token;
  const tokenBanner = needsToken
    ? `<div class="welcome-token-card">
         ${icon("key", "icon-lg")}
         <div class="welcome-token-body">
           <strong>Private Local Workspace</strong><br/>
           Generate a personal token to save chats and sync across PC &amp; mobile, or paste an existing one in Settings.
         </div>
         <div class="welcome-token-actions">
           <button type="button" id="welcome-gen-btn" class="btn btn-sm btn-primary">Generate Token</button>
           <button type="button" id="welcome-paste-btn" class="btn btn-sm btn-secondary">Paste</button>
         </div>
       </div>`
    : "";

  const robotSvg = `
    <svg viewBox="0 0 180 180" class="la-hero-robot" aria-hidden="true">
      <defs>
        <linearGradient id="laHeadG" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="#ffffff"/>
          <stop offset="100%" stop-color="#dbeafe"/>
        </linearGradient>
        <linearGradient id="laRingG" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0%" stop-color="#8b5cf6"/>
          <stop offset="50%" stop-color="#3b82f6"/>
          <stop offset="100%" stop-color="#22d3ee"/>
        </linearGradient>
      </defs>
      <ellipse cx="90" cy="112" rx="76" ry="26" fill="none" stroke="url(#laRingG)" stroke-width="2.5" opacity="0.55" transform="rotate(-10 90 112)"/>
      <ellipse cx="90" cy="112" rx="60" ry="19" fill="none" stroke="#38bdf8" stroke-width="1.6" opacity="0.45" transform="rotate(-10 90 112)"/>
      <line x1="90" y1="26" x2="90" y2="48" stroke="#93c5fd" stroke-width="6" stroke-linecap="round"/>
      <circle cx="90" cy="22" r="9" fill="#38bdf8"/>
      <circle cx="87" cy="19" r="3" fill="#fff"/>
      <rect x="28" y="68" width="14" height="34" rx="7" fill="#3b82f6"/>
      <rect x="138" y="68" width="14" height="34" rx="7" fill="#6366f1"/>
      <rect x="38" y="46" width="104" height="78" rx="34" fill="url(#laHeadG)"/>
      <rect x="52" y="61" width="76" height="48" rx="22" fill="#0f172a"/>
      <rect x="66" y="75" width="15" height="20" rx="7.5" fill="#7dd3fc"/>
      <rect x="99" y="75" width="15" height="20" rx="7.5" fill="#7dd3fc"/>
      <path d="M80 99 Q90 107 100 99" fill="none" stroke="#38bdf8" stroke-width="3.5" stroke-linecap="round"/>
      <rect x="58" y="128" width="64" height="32" rx="16" fill="url(#laHeadG)" opacity="0.92"/>
      <circle cx="90" cy="144" r="6" fill="url(#laRingG)"/>
    </svg>`;

  const miniRobotSvg = `
    <svg viewBox="0 0 64 64" width="44" height="44" aria-hidden="true">
      <line x1="32" y1="10" x2="32" y2="18" stroke="#60a5fa" stroke-width="3" stroke-linecap="round"/>
      <circle cx="32" cy="8" r="4" fill="#22d3ee"/>
      <rect x="7" y="28" width="6" height="13" rx="3" fill="#3b82f6"/>
      <rect x="51" y="28" width="6" height="13" rx="3" fill="#6366f1"/>
      <rect x="12" y="18" width="40" height="30" rx="14" fill="#fff"/>
      <rect x="18" y="24" width="28" height="18" rx="9" fill="#0f172a"/>
      <rect x="23" y="29" width="5.5" height="8" rx="2.7" fill="#e0f2fe"/>
      <rect x="35.5" y="29" width="5.5" height="8" rx="2.7" fill="#e0f2fe"/>
    </svg>`;

  const features = [
    { ic: "message", cls: "p-violet", title: "AI Chat", desc: "Get instant answers, ideas and solutions.", cta: "Start chatting →", action: "focus" },
    { ic: "mic", cls: "p-indigo", title: "Voice Assistant", desc: "Just say “Hey Lite” and let the magic happen.", cta: "Open voice →", action: "voice" },
    { ic: "cpu", cls: "p-blue", title: "PC Control", desc: "Open apps, inspect status & automate workflows.", cta: "Check status →", prompt: "Get my PC system status" },
    { ic: "wrench", cls: "p-purple", title: "Powerful Tools", desc: "Search web, news, workspace files & math.", cta: "List files →", prompt: "List files in my workspace" },
    { ic: "spark", cls: "p-cyan", title: "Multi-Platform", desc: "On web, mobile & desktop. Always synced.", cta: "Open settings →", action: "settings" },
  ];

  els.chat.innerHTML = `
    <div class="la-home">
      ${tokenBanner}

      <section class="la-hero">
        <div class="la-hero-left">
          <div class="la-pill-eyebrow">${icon("spark", "icon-sm")} Your Smart AI Assistant</div>
          <h1 class="la-hero-title">
            Meet <span class="la-grad-text">LiteAgent</span><br/>
            Your Personal AI Companion
          </h1>
          <p class="la-hero-sub">
            Chat, search, create, and get things done — all with the power of local AI, across all your devices.
          </p>
          <div class="la-hero-checks">
            <span>${icon("check", "icon-sm")} Voice &amp; Text AI</span>
            <span>${icon("check", "icon-sm")} MCP Tools</span>
            <span>${icon("check", "icon-sm")} Multi-Platform</span>
            <span>${icon("check", "icon-sm")} 100% Local</span>
          </div>
          <div class="la-hero-ctas">
            <button type="button" id="la-try-btn" class="la-cta-primary">▶ Try LiteAgent Now</button>
            <button type="button" id="la-voice-btn" class="la-cta-ghost">${icon("mic", "icon-sm")} Say “Hey Lite”</button>
            <a id="la-download-apk-btn" href="${escapeHtml(apiUrl("/download/android"))}" download="LiteAgent.apk" class="la-cta-ghost" style="text-decoration:none;">${icon("smartphone", "icon-sm")} Download Android App</a>
          </div>
        </div>

        <div class="la-hero-right">
          <div class="la-orbit-wrap">
            <span class="la-float-chip c1">${icon("message", "icon-sm")}</span>
            <span class="la-float-chip c2">${icon("mic", "icon-sm")}</span>
            <span class="la-float-chip c3">${icon("folder", "icon-sm")}</span>
            <span class="la-float-chip c4">${icon("cpu", "icon-sm")}</span>
            ${robotSvg}
          </div>

          <div class="la-mini-card">
            ${miniRobotSvg}
            <strong>How can I help you?</strong>
            <div class="la-mini-actions">
              <button type="button" id="la-mini-chat">${icon("message", "icon-sm")}<span>Chat</span></button>
              <button type="button" id="la-mini-voice">${icon("mic", "icon-sm")}<span>Voice</span></button>
              <button type="button" id="la-mini-settings">${icon("settings", "icon-sm")}<span>Settings</span></button>
            </div>
          </div>
        </div>
      </section>

      <section class="la-feature-grid" aria-label="LiteAgent features">
        ${features.map((f, idx) => `
          <button type="button" class="la-feature-card" data-fidx="${idx}">
            <span class="la-feature-ic ${f.cls}">${icon(f.ic)}</span>
            <span class="la-feature-title">${escapeHtml(f.title)}</span>
            <span class="la-feature-desc">${escapeHtml(f.desc)}</span>
            <span class="la-feature-cta">${escapeHtml(f.cta)}</span>
          </button>`).join("")}
      </section>

      <section class="la-bottom-strip">
        <div class="la-strip-main">
          <span class="la-strip-tag">One Assistant. Everywhere.</span>
          <h2>Smarter. Faster. <span class="la-grad-text">Together.</span></h2>
          <p>Experience the power of LiteAgent across all your devices with private local execution and real-time streaming.</p>
          <div class="la-platform-pills">
            <span>${icon("globe", "icon-sm")} Web App</span>
            <a href="${escapeHtml(apiUrl("/download/android"))}" download="LiteAgent.apk" style="color:inherit;text-decoration:none;display:inline-flex;align-items:center;gap:6px;">${icon("smartphone", "icon-sm")} Mobile App (APK)</a>
            <span>${icon("monitor", "icon-sm")} Desktop App</span>
          </div>
        </div>
        <div class="la-strip-checks">
          <span>${icon("check", "icon-sm")} Real-time SSE Responses</span>
          <span>${icon("check", "icon-sm")} 3-Tier HITL Safety</span>
          <span>${icon("check", "icon-sm")} Wake Word &amp; Voice</span>
          <span>${icon("check", "icon-sm")} Secure &amp; Private</span>
          <span>${icon("check", "icon-sm")} MCP Extensible</span>
        </div>
      </section>
    </div>`;

  const focusComposer = () => {
    els.prompt.focus();
    els.prompt.scrollIntoView({ behavior: "smooth", block: "center" });
  };
  const openVoice = () => voiceOverlay?.open({ autoListen: true });
  const runPrompt = (text) => {
    els.prompt.value = text;
    autoGrowPrompt();
    updateSendEnabled();
    els.composerForm.requestSubmit();
  };

  $("la-try-btn")?.addEventListener("click", focusComposer);
  $("la-voice-btn")?.addEventListener("click", openVoice);
  $("la-mini-chat")?.addEventListener("click", focusComposer);
  $("la-mini-voice")?.addEventListener("click", openVoice);
  $("la-mini-settings")?.addEventListener("click", () => openSettings());

  els.chat.querySelectorAll(".la-feature-card").forEach((card) => {
    card.addEventListener("click", () => {
      const f = features[Number(card.dataset.fidx)];
      if (!f) return;
      if (f.prompt) runPrompt(f.prompt);
      else if (f.action === "voice") openVoice();
      else if (f.action === "settings") openSettings();
      else focusComposer();
    });
  });

  const genBtn = $("welcome-gen-btn");
  if (genBtn) genBtn.addEventListener("click", openGenerateTokenFlow);
  const pasteBtn = $("welcome-paste-btn");
  if (pasteBtn) pasteBtn.addEventListener("click", () => { openSettings(); els.settingsTokenInput.focus(); });
}

// ==================== AGENT ACTIVITY CARD ====================
function createActivityCard({ open = false } = {}) {
  const card = document.createElement("div");
  card.className = `activity-card${open ? " open" : ""}`;
  card.innerHTML = `
    <button type="button" class="activity-summary" aria-expanded="${open ? "true" : "false"}">
      <span class="activity-state-icon">${icon("activity", "icon-sm")}</span>
      <span class="activity-label">Preparing request</span>
      <span class="activity-meta">
        <span class="activity-count"></span>
        <span class="activity-dur mono"></span>
        <span class="activity-chevron">${icon("chevronRight", "icon-sm")}</span>
      </span>
    </button>
    <div class="activity-body"></div>`;

  const summaryBtn = card.querySelector(".activity-summary");
  summaryBtn.addEventListener("click", () => {
    const isOpen = card.classList.toggle("open");
    summaryBtn.setAttribute("aria-expanded", isOpen ? "true" : "false");
  });

  const bodyEl = card.querySelector(".activity-body");
  const iconEl = card.querySelector(".activity-state-icon");
  const labelEl = card.querySelector(".activity-label");
  const countEl = card.querySelector(".activity-count");
  const durEl = card.querySelector(".activity-dur");
  let stepCount = 0;

  return {
    el: card,
    setState(mode, label, iconName = null) {
      card.classList.remove("running", "done", "failed", "waiting");
      if (mode) card.classList.add(mode);
      labelEl.textContent = label;
      if (mode === "running") {
        iconEl.innerHTML = '<span class="spinner" style="width:12px;height:12px;border-width:1.8px;"></span>';
      } else {
        iconEl.innerHTML = icon(
          iconName || (mode === "done" ? "check" : mode === "failed" ? "alertCircle" : mode === "waiting" ? "shieldAlert" : "activity"),
          "icon-sm"
        );
      }
    },
    setDuration(ms) {
      durEl.textContent = formatDuration(ms);
    },
    addToolStep({ tool_name, risk_tier, args, approval_status = null, output_preview = null, duration_ms = null }) {
      stepCount++;
      countEl.textContent = `${stepCount} tool${stepCount === 1 ? "" : "s"}`;
      const tier = Number(risk_tier ?? 0);
      const step = document.createElement("div");
      step.className = "activity-step";
      const argsStr = typeof args === "string" ? args : JSON.stringify(args ?? {}, null, 2);
      step.innerHTML = `
        <div class="activity-step-head">
          <span class="tier-badge tier-${tier}">T${tier}</span>
          <span class="activity-step-name">${escapeHtml(tool_name)}</span>
          ${approval_status ? `<span class="audit-status ${escapeHtml(approval_status)}">${escapeHtml(approval_status)}</span>` : ""}
          <span class="activity-step-dur">${duration_ms != null ? formatDuration(duration_ms) : "running…"}</span>
        </div>
        <pre class="step-args">${escapeHtml(argsStr)}</pre>
        ${output_preview != null ? `<pre class="step-out">${escapeHtml(output_preview)}</pre>` : ""}`;
      bodyEl.appendChild(step);
      return {
        setResult({ ok = true, output_preview: out = "", duration_ms: dur = null }) {
          step.querySelector(".activity-step-dur").textContent = dur != null ? formatDuration(dur) : (ok ? "done" : "failed");
          let outEl = step.querySelector(".step-out");
          if (!outEl) {
            outEl = document.createElement("pre");
            outEl.className = "step-out";
            step.appendChild(outEl);
          }
          outEl.textContent = out || (ok ? "(no output)" : "(failed)");
        },
      };
    },
    addNote(text) {
      const n = document.createElement("div");
      n.style.cssText = "font-size:0.72rem;color:var(--text-muted);padding:2px 4px;";
      n.textContent = text;
      bodyEl.appendChild(n);
    },
    hasSteps() { return stepCount > 0; },
  };
}

// ==================== MESSAGE RENDERING ====================
function clearLastMarkers() {
  els.chat.querySelectorAll(".msg-group.last").forEach((el) => el.classList.remove("last"));
}

function appendUserMessage(content, { timestamp = new Date().toISOString(), images = [] } = {}) {
  clearLastMarkers();
  const group = document.createElement("div");
  group.className = "msg-group";
  const imgHtml = images.length
    ? `<div class="msg-user-images">${images.map((src) => `<img src="${escapeHtml(src)}" alt="Attachment" />`).join("")}</div>`
    : "";
  group.innerHTML = `
    <div class="msg-user-wrap">
      ${imgHtml}
      <div class="msg-user">${escapeHtml(content)}</div>
      <div class="msg-meta-bar">
        <span class="meta-time">${escapeHtml(formatTime(timestamp))}</span>
        <button type="button" class="msg-action-btn" data-act="copy" title="Copy prompt">${icon("copy", "icon-sm")}<span>Copy</span></button>
      </div>
    </div>`;
  group.querySelector('[data-act="copy"]').addEventListener("click", (e) => copyText(content, e.currentTarget));
  els.chat.appendChild(group);
  return group;
}

function appendAssistantShell({ timestamp = new Date().toISOString(), promptForRegen = null, modelLabel = "", routeLabel = "" } = {}) {
  clearLastMarkers();
  const group = document.createElement("div");
  group.className = "msg-group last";
  group.innerHTML = `
    <div class="msg-assistant-wrap">
      <div class="assistant-avatar">${icon("logo", "icon-sm")}</div>
      <div class="assistant-col">
        <div class="activity-slot"></div>
        <div class="approval-slot"></div>
        <div class="prose"></div>
        <div class="msg-meta-bar">
          <span class="meta-time">${escapeHtml(formatTime(timestamp))}</span>
          <button type="button" class="msg-action-btn" data-act="copy" title="Copy response">${icon("copy", "icon-sm")}<span>Copy</span></button>
          <button type="button" class="msg-action-btn ${promptForRegen ? "" : "hidden"}" data-act="regen" title="Regenerate response">${icon("refresh", "icon-sm")}<span>Regenerate</span></button>
          ${modelLabel ? `<span class="meta-tag">${escapeHtml(modelLabel)}</span>` : ""}
          ${routeLabel && routeLabel !== "default" ? `<span class="meta-tag">${escapeHtml(routeLabel)}</span>` : ""}
        </div>
      </div>
    </div>`;

  let rawText = "";
  const avatar = group.querySelector(".assistant-avatar");
  const activitySlot = group.querySelector(".activity-slot");
  const approvalSlot = group.querySelector(".approval-slot");
  const prose = group.querySelector(".prose");
  const copyBtn = group.querySelector('[data-act="copy"]');
  const regenBtn = group.querySelector('[data-act="regen"]');
  const metaBar = group.querySelector(".msg-meta-bar");

  copyBtn.addEventListener("click", () => copyText(rawText, copyBtn));
  if (promptForRegen) {
    regenBtn.addEventListener("click", () => {
      if (state.streaming) return;
      submitPrompt(promptForRegen, []);
    });
  }

  els.chat.appendChild(group);
  return {
    group,
    avatar,
    activitySlot,
    approvalSlot,
    prose,
    metaBar,
    setText(text, { streaming = false } = {}) {
      rawText = text;
      prose.innerHTML = renderMarkdown(text, { streaming });
    },
    setMetaTag(label) {
      if (!label) return;
      const existing = [...metaBar.querySelectorAll(".meta-tag")].some((t) => t.textContent === label);
      if (existing) return;
      const span = document.createElement("span");
      span.className = "meta-tag";
      span.textContent = label;
      metaBar.appendChild(span);
    },
  };
}

// Delegated copy button for code blocks inside chat
els.chat.addEventListener("click", (e) => {
  const btn = e.target.closest(".code-copy-btn");
  if (!btn) return;
  try {
    const code = decodeURIComponent(btn.dataset.copy || "");
    copyText(code, btn);
  } catch {}
});

// ==================== HITL APPROVAL (APPROVE ONCE / REJECT / REMEMBER) ====================
function renderApprovalCard(ev, slot) {
  const id = ev?.approval_id;
  if (!id || state.resolvedApprovals.has(id)) return;
  if (document.querySelector(`[data-approval-id="${CSS.escape(id)}"]`)) return;

  const tier = Number(ev.risk_tier ?? 1);
  const sensitive = Boolean(ev.sensitive_safeguard);
  const card = document.createElement("div");
  card.className = `approval-card${tier >= 2 || sensitive ? " tier2" : ""}`;
  card.dataset.approvalId = id;
  card.innerHTML = `
    <div class="approval-head">
      <div class="approval-title">
        ${icon("shieldAlert")}
        <span>Approval required: <span class="mono">${escapeHtml(ev.tool_name)}</span></span>
        <span class="tier-badge tier-${tier}">T${tier}</span>
        ${sensitive ? `<span class="perm-safeguard-pill">Sensitive safeguard</span>` : ""}
      </div>
      <span class="approval-timer">05:00</span>
    </div>
    <div class="approval-detail-grid">
      ${ev.category ? `<div class="approval-detail-row"><strong>Category:</strong><span>${escapeHtml(ev.category)}${ev.server_name ? ` · <code>${escapeHtml(ev.server_name)}</code>` : ""}</span></div>` : ""}
      ${ev.target_resource ? `<div class="approval-detail-row"><strong>Target:</strong><span class="mono">${escapeHtml(ev.target_resource)}</span></div>` : ""}
      ${ev.consequences ? `<div class="approval-detail-row"><strong>Impact:</strong><span>${escapeHtml(ev.consequences)}</span></div>` : ""}
    </div>
    <pre class="approval-args">${escapeHtml(JSON.stringify(ev.args ?? {}, null, 2))}</pre>
    <div class="approval-remember-row">
      <select class="perm-select approval-remember-select" aria-label="Change permission for future runs">
        <option value="">This time only (Ask again)</option>
        <option value="always_allow">Remember: Always Allow</option>
        <option value="ask_me">Remember: Ask Me</option>
        <option value="always_reject">Remember: Always Reject</option>
      </select>
      <div class="approval-actions">
        <button type="button" class="btn btn-sm btn-danger" data-d="reject">Reject</button>
        <button type="button" class="btn btn-sm btn-primary" data-d="approve">Approve Once</button>
      </div>
    </div>`;

  const timerEl = card.querySelector(".approval-timer");
  const rememberEl = card.querySelector(".approval-remember-select");
  const approveBtn = card.querySelector('[data-d="approve"]');
  rememberEl.addEventListener("change", () => {
    approveBtn.textContent = rememberEl.value === "always_allow"
      ? "Approve & Remember"
      : "Approve Once";
  });

  const expiresMs = Date.parse(ev.expires_at) || Date.now() + 300000;
  const dismiss = () => {
    const t = state.approvalTimers.get(id);
    if (t) { clearInterval(t); state.approvalTimers.delete(id); }
    state.resolvedApprovals.add(id);
    card.remove();
  };

  const timer = setInterval(() => {
    const sec = Math.max(0, Math.floor((expiresMs - Date.now()) / 1000));
    timerEl.textContent = `${String(Math.floor(sec / 60)).padStart(2, "0")}:${String(sec % 60).padStart(2, "0")}`;
    if (sec <= 0) dismiss();
  }, 1000);
  state.approvalTimers.set(id, timer);

  card.querySelectorAll("button[data-d]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const decision = btn.dataset.d;
      const rememberMode = rememberEl.value || null;
      // Dismiss immediately so it never gets stuck on 404/timeout
      dismiss();
      api.decideApproval(state.token, id, decision, rememberMode)
        .then(() => {
          const suffix = rememberMode ? ` (saved: ${rememberMode.replace(/_/g, " ")})` : "";
          toast(
            (decision === "approve" ? `Approved ${ev.tool_name}` : `Rejected ${ev.tool_name}`) + suffix,
            decision === "approve" ? "ok" : "info"
          );
        })
        .catch((err) => {
          if (err.status !== 404) toast(`Approval error: ${err.message}`, "err");
        });
    });
  });

  slot.appendChild(card);
  scrollToBottom(true);
}

// ==================== LOAD SESSION HISTORY ====================
async function selectSession(id) {
  if (state.streaming) stopGeneration();
  state.sessionId = id;
  closeMobileSidebar();
  renderSessions();

  try {
    const data = await api.getSessionMessages(state.token, id);
    els.chat.innerHTML = "";
    const msgs = data.messages || [];
    const traces = data.tool_traces || [];

    // Distribute historical tool traces cleanly to the last assistant message if timestamps overlap
    const traceBuckets = new Map();
    const assistantIndices = msgs.map((m, i) => (m.role === "assistant" ? i : -1)).filter((i) => i >= 0);
    for (const tr of traces) {
      const trTime = Date.parse(tr.created_at || "") || 0;
      let targetIdx = assistantIndices.find((idx) => (Date.parse(msgs[idx].created_at || "") || 0) >= trTime);
      if (targetIdx === undefined && assistantIndices.length) targetIdx = assistantIndices[assistantIndices.length - 1];
      if (targetIdx !== undefined) {
        if (!traceBuckets.has(targetIdx)) traceBuckets.set(targetIdx, []);
        traceBuckets.get(targetIdx).push(tr);
      }
    }

    let lastUserText = null;
    for (let i = 0; i < msgs.length; i++) {
      const m = msgs[i];
      if (m.role === "user") {
        lastUserText = m.content;
        appendUserMessage(m.content, { timestamp: m.created_at });
      } else if (m.role === "assistant") {
        const shell = appendAssistantShell({
          timestamp: m.created_at,
          promptForRegen: lastUserText,
        });
        const bucket = traceBuckets.get(i);
        if (bucket && bucket.length) {
          const act = createActivityCard({ open: false });
          let totalMs = 0;
          for (const tr of bucket) {
            totalMs += Number(tr.duration_ms || 0);
            act.addToolStep({
              tool_name: tr.tool_name,
              risk_tier: tr.risk_tier,
              args: tr.args_json,
              approval_status: tr.approval_status,
              output_preview: tr.output_preview || "",
              duration_ms: tr.duration_ms,
            });
          }
          act.setState("done", `Completed ${bucket.length} tool step${bucket.length === 1 ? "" : "s"}`);
          if (totalMs > 0) act.setDuration(totalMs);
          shell.activitySlot.appendChild(act.el);
        }
        shell.setText(m.content || "");
      }
    }

    if (!msgs.length) renderWelcome();
    scrollToBottom(true);
  } catch (err) {
    toast(`Failed to load conversation: ${err.message}`, "err");
  }
}

// ==================== CHAT STREAMING ====================
function setStreamingUI(active) {
  state.streaming = active;
  els.stopBtn.classList.toggle("hidden", !active);
  els.sendBtn.classList.toggle("hidden", active);
  updateSendEnabled();
}

function stopGeneration() {
  const rid = state.taskRunId;
  state.taskRunId = null;
  if (state.abortCtrl) {
    state.abortCtrl.abort();
    state.abortCtrl = null;
  }
  setStreamingUI(false);
  if (rid && state.token) {
    api.cancelTask(state.token, rid).catch(() => {});
  }
}

async function submitPrompt(promptText, images = []) {
  const prompt = promptText.trim();
  if (!prompt || state.streaming) return;
  if (!state.token) {
    toast("Generate or paste a personal token first", "err");
    openSettings();
    return;
  }

  if (els.chat.querySelector(".welcome, .la-home")) els.chat.innerHTML = "";
  const previewSrcs = images.map((im) => im.dataUrl);
  appendUserMessage(prompt, { images: previewSrcs });

  const shell = appendAssistantShell({ promptForRegen: prompt });
  shell.avatar.classList.add("running");
  const activity = createActivityCard({ open: false });
  activity.setState("running", "Preparing request");
  shell.activitySlot.appendChild(activity.el);

  shell.prose.innerHTML = `<div class="thinking-line"><span class="spinner"></span><span>Waiting for LiteAgent…</span></div>`;
  scrollToBottom(true);

  const startedAt = performance.now();
  let accText = "";
  let displayedLen = 0;
  let currentStepHandle = null;
  let rafId = null;
  let drainResolve = null;
  let streamEnded = false;
  let aborted = false;
  let failed = false;
  let gotAnyEvent = false;
  let doneStatus = "completed";

  // Smooth adaptive char-by-char reveal (~1-2 chars/frame for short bursts, faster catch-up on long replies).
  const stepTypewriter = () => {
    rafId = null;
    if (aborted) {
      if (drainResolve) { const r = drainResolve; drainResolve = null; r(); }
      return;
    }
    const remaining = accText.length - displayedLen;
    if (remaining > 0) {
      const step = streamEnded
        ? Math.max(2, Math.min(28, Math.ceil(remaining / 10)))
        : Math.max(1, Math.min(12, Math.ceil(remaining / 18)));
      let nextLen = Math.min(accText.length, displayedLen + step);
      // Avoid splitting UTF-16 surrogate pairs (e.g. emojis) mid-character.
      const code = accText.charCodeAt(nextLen - 1);
      if (code >= 0xd800 && code <= 0xdbff && nextLen < accText.length) nextLen += 1;
      displayedLen = nextLen;
      const stick = isNearBottom();
      shell.setText(accText.slice(0, displayedLen), { streaming: state.streaming || !streamEnded || displayedLen < accText.length });
      if (stick) scrollToBottom(true);
    }
    if (displayedLen < accText.length && !aborted) {
      rafId = requestAnimationFrame(stepTypewriter);
    } else if (streamEnded && drainResolve) {
      const r = drainResolve;
      drainResolve = null;
      r();
    }
  };
  const scheduleRender = () => {
    if (rafId === null && !aborted) {
      rafId = requestAnimationFrame(stepTypewriter);
    }
  };
  const waitForDrain = () =>
    new Promise((resolve) => {
      if (aborted || displayedLen >= accText.length) {
        resolve();
        return;
      }
      drainResolve = resolve;
      scheduleRender();
    });

  state.abortCtrl = new AbortController();
  setStreamingUI(true);

  const payload = {
    prompt,
    session_id: state.sessionId,
    max_steps: state.maxSteps,
    temperature: state.temperature,
    ...(state.modelOverride ? { model_override: state.modelOverride } : {}),
    ...(state.systemPrompt.trim() ? { system_prompt: state.systemPrompt.trim() } : {}),
    ...(images.length ? { images: images.map((im) => im.b64) } : {}),
  };

  try {
    await api.streamChat(state.token, payload, {
      signal: state.abortCtrl.signal,
      onEvent(ev, data) {
        gotAnyEvent = true;
        if (ev === "status") {
          if (data.session_id) state.sessionId = data.session_id;
          if (data.task_run_id) state.taskRunId = data.task_run_id;
          if (data.model) shell.setMetaTag(data.model);
          if (data.route && data.route !== "default") shell.setMetaTag(data.route);
          if (data.stage === "planning") activity.setState("running", "Thinking");
          else if (data.stage === "calling_tool") activity.setState("running", "Calling MCP tools");
          else if (data.stage === "waiting_approval") activity.setState("waiting", "Waiting for approval");
          activity.setDuration(performance.now() - startedAt);
        } else if (ev === "tool_start") {
          const cat = classifyToolAction(data.tool_name);
          activity.setState("running", cat.label, cat.icon);
          currentStepHandle = activity.addToolStep({
            tool_name: data.tool_name,
            risk_tier: data.risk_tier,
            args: data.args,
          });
          scrollToBottom();
        } else if (ev === "approval_required") {
          activity.setState("waiting", "Waiting for your approval");
          renderApprovalCard(data, shell.approvalSlot);
          if (voiceAssistant?.isTtsEnabled()) {
            const label = String(data.tool_name || "this action").replace(/_/g, " ");
            voiceAssistant.speak(`Confirmation required before executing ${label}. Please approve or reject in the interface.`);
          }
        } else if (ev === "tool_result") {
          activity.setState("running", "Processing results");
          if (currentStepHandle) {
            currentStepHandle.setResult(data);
            currentStepHandle = null;
          }
          activity.setDuration(performance.now() - startedAt);
          scrollToBottom();
        } else if (ev === "token") {
          if (!accText) activity.setState("running", "Generating response");
          accText += data.delta || "";
          scheduleRender();
        } else if (ev === "error") {
          failed = true;
          activity.setState("failed", "Task failed");
          activity.addNote(data.message || "Execution error");
          shell.prose.innerHTML = `<div class="error-inline">${icon("alertCircle", "icon-sm")}<span>${escapeHtml(data.message || "An error occurred.")}</span></div>`;
          scrollToBottom();
        } else if (ev === "done") {
          doneStatus = data.status || "completed";
          activity.setDuration(performance.now() - startedAt);
        }
      },
    });

    streamEnded = true;
    if (accText && !failed) {
      await waitForDrain();
      shell.setText(accText, { streaming: false });
    }
    if (!failed) {
      if (!gotAnyEvent) {
        activity.setState("failed", "Stream interrupted");
        shell.prose.innerHTML = `<div class="error-inline">${icon("alertCircle", "icon-sm")}<span>Connection closed before the agent responded.</span></div>`;
      } else if (doneStatus === "cancelled") {
        activity.setState("failed", "Stopped", "square");
      } else {
        activity.setState("done", activity.hasSteps() ? "Task completed" : "Response completed");
        if (accText && voiceAssistant?.isTtsEnabled()) {
          voiceAssistant.speak(accText);
        }
      }
    }
    activity.setDuration(performance.now() - startedAt);
    refreshSessions();
  } catch (err) {
    aborted = true;
    if (rafId !== null) { cancelAnimationFrame(rafId); rafId = null; }
    if (err.name === "AbortError") {
      activity.setState("failed", "Stopped", "square");
      activity.setDuration(performance.now() - startedAt);
      const shown = accText.slice(0, displayedLen);
      if (shown) shell.setText(shown, { streaming: false });
      else shell.prose.innerHTML = `<span style="color:var(--text-faint);font-size:0.86rem;">Generation stopped.</span>`;
    } else {
      activity.setState("failed", "Task failed");
      activity.addNote(err.message);
      shell.prose.innerHTML = `<div class="error-inline">${icon("alertCircle", "icon-sm")}<span>${escapeHtml(err.message)}</span></div>`;
      if (err.status === 401) toast("Invalid or expired token — check Settings", "err");
    }
  } finally {
    if (rafId !== null) { cancelAnimationFrame(rafId); rafId = null; }
    shell.avatar.classList.remove("running");
    state.abortCtrl = null;
    state.taskRunId = null;
    setStreamingUI(false);
    scrollToBottom();
  }
}

// ==================== ATTACHMENTS ====================
function updateAttachStrip() {
  els.attachStrip.classList.toggle("hidden", !state.attachments.length);
  els.attachStrip.innerHTML = state.attachments
    .map(
      (att, idx) => `
      <div class="attach-thumb" title="${escapeHtml(att.name)}">
        <img src="${escapeHtml(att.dataUrl)}" alt="${escapeHtml(att.name)}" />
        <button type="button" class="attach-remove" data-rm="${idx}" aria-label="Remove image">${icon("x", "icon-sm")}</button>
      </div>`
    )
    .join("");
  els.attachStrip.querySelectorAll("[data-rm]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.attachments.splice(Number(btn.dataset.rm), 1);
      updateAttachStrip();
      updateSendEnabled();
    });
  });
}

function addImageFiles(fileList) {
  const files = [...fileList].filter((f) => f.type.startsWith("image/"));
  if (!files.length) return;
  for (const file of files) {
    if (state.attachments.length >= 4) {
      toast("Maximum 4 images per message", "info");
      break;
    }
    const reader = new FileReader();
    reader.onload = () => {
      const dataUrl = String(reader.result || "");
      state.attachments.push({ name: file.name || "image", dataUrl, b64: dataUrl });
      updateAttachStrip();
      updateSendEnabled();
    };
    reader.readAsDataURL(file);
  }
}

// ==================== COMPOSER ====================
function autoGrowPrompt() {
  els.prompt.style.height = "auto";
  els.prompt.style.height = `${Math.min(els.prompt.scrollHeight, 196)}px`;
}

function updateSendEnabled() {
  els.sendBtn.disabled = state.streaming || !els.prompt.value.trim();
}

// ==================== POPOVERS (MODEL & MCP) ====================
function closePopovers() {
  els.modelPopover.classList.add("hidden");
  els.mcpPopover.classList.add("hidden");
  els.modelBtn.setAttribute("aria-expanded", "false");
  els.mcpBtn.setAttribute("aria-expanded", "false");
}

function positionPopover(popover, anchor) {
  const rect = anchor.getBoundingClientRect();
  popover.style.top = `${Math.min(rect.bottom + 6, window.innerHeight - 120)}px`;
  const popW = Math.min(340, window.innerWidth - 16);
  popover.style.width = `${popW}px`;
  const left = Math.max(8, Math.min(rect.left, window.innerWidth - popW - 8));
  popover.style.left = `${left}px`;
}

async function openModelPopover(anchor) {
  const wasOpen = !els.modelPopover.classList.contains("hidden");
  closePopovers();
  if (wasOpen) return;

  els.modelPopover.innerHTML = `<div class="popover-head"><span class="popover-title">Models</span></div><div style="padding:12px;font-size:0.8rem;color:var(--text-muted);">Loading models…</div>`;
  positionPopover(els.modelPopover, anchor);
  els.modelPopover.classList.remove("hidden");
  els.modelBtn.setAttribute("aria-expanded", "true");

  if (!state.token) {
    const def = state.health?.active_model || "local";
    els.modelPopover.innerHTML = `
      <div class="popover-head"><span class="popover-title">Active Model</span></div>
      <div class="model-opt selected">
        <div class="model-opt-top"><span class="status-dot ${state.health?.llm_reachable ? "ok" : "warn"}"></span><span class="model-opt-name">${escapeHtml(def)}</span><span class="cap-chip default">Default</span></div>
        <span style="font-size:0.74rem;color:var(--text-muted);">Connect a token to browse and switch all local models.</span>
      </div>`;
    return;
  }

  try {
    const data = await api.listModels(state.token);
    state.models = data.models || [];
    const active = getActiveModelName();
    const selectable = state.models.filter((m) => m.selectable !== false);
    if (!selectable.length) {
      els.modelPopover.innerHTML = `<div class="popover-head"><span class="popover-title">Models</span></div><div style="padding:12px;font-size:0.8rem;color:var(--text-muted);">No local models detected. Ensure Ollama is running.</div>`;
      return;
    }
    const head = `<div class="popover-head"><span class="popover-title">Available Models</span><span style="font-size:0.68rem;color:${data.provider_reachable ? "var(--ok)" : "var(--warn)"};">${data.provider_reachable ? "Online" : "Unreachable"}</span></div>`;
    const rows = selectable
      .map((m) => {
        const isSel = m.id === active;
        const caps = (m.capabilities || []).map((c) => `<span class="cap-chip">${escapeHtml(c)}</span>`).join("");
        return `
          <button type="button" class="model-opt ${isSel ? "selected" : ""}" data-mid="${escapeHtml(m.id)}">
            <div class="model-opt-top">
              <span class="status-dot ${m.available ? "ok" : "warn"}"></span>
              <span class="model-opt-name">${escapeHtml(m.name)}</span>
              <span class="model-opt-provider">${escapeHtml(m.provider)}</span>
              ${isSel ? icon("check", "icon-sm") : ""}
            </div>
            <div class="model-opt-caps">
              ${m.is_default ? '<span class="cap-chip default">Default</span>' : ""}
              ${caps}
            </div>
          </button>`;
      })
      .join("");
    els.modelPopover.innerHTML = head + rows;
    els.modelPopover.querySelectorAll(".model-opt[data-mid]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const mid = btn.dataset.mid;
        state.modelOverride = mid === data.default_model ? "" : mid;
        localStorage.setItem(STORAGE.modelOverride, state.modelOverride);
        updateModelDisplay();
        closePopovers();
        toast(`Model set to ${mid}`, "ok");
      });
    });
  } catch (err) {
    els.modelPopover.innerHTML = `<div class="popover-head"><span class="popover-title">Models</span></div><div style="padding:12px;font-size:0.8rem;color:var(--danger-text);">${escapeHtml(err.message)}</div>`;
  }
}

async function openMcpPopover() {
  const wasOpen = !els.mcpPopover.classList.contains("hidden");
  closePopovers();
  if (wasOpen) return;

  els.mcpPopover.innerHTML = `<div class="popover-head"><span class="popover-title">MCP Servers</span></div><div style="padding:12px;font-size:0.8rem;color:var(--text-muted);">Loading servers…</div>`;
  positionPopover(els.mcpPopover, els.mcpBtn);
  els.mcpPopover.classList.remove("hidden");
  els.mcpBtn.setAttribute("aria-expanded", "true");

  if (!state.token) {
    const servers = state.health?.mcp_servers || {};
    const entries = Object.entries(servers);
    els.mcpPopover.innerHTML = `
      <div class="popover-head"><span class="popover-title">MCP Servers (${state.health?.active_mcp_servers ?? 0})</span></div>
      ${entries.length ? entries.map(([name, st]) => `<div class="mcp-server-row"><div class="mcp-server-info"><span class="status-dot ${st === "ready" ? "ok" : "warn"}"></span><span class="mcp-server-name">${escapeHtml(name)}</span></div><span class="mcp-server-count">${escapeHtml(st)}</span></div>`).join("") : '<div style="padding:10px;font-size:0.8rem;color:var(--text-muted);">No MCP data yet.</div>'}`;
    return;
  }

  try {
    state.tools = await api.listTools(state.token);
    const byServer = new Map();
    for (const t of state.tools) {
      if (!byServer.has(t.server_name)) byServer.set(t.server_name, []);
      byServer.get(t.server_name).push(t);
    }
    const rows = [...byServer.entries()]
      .map(([srv, list]) => {
        const enabled = list.some((t) => t.enabled);
        const healthy = list.some((t) => t.available);
        return `
          <div class="mcp-server-row">
            <div class="mcp-server-info">
              <span class="status-dot ${healthy ? (enabled ? "ok" : "") : "warn"}"></span>
              <span class="mcp-server-name">${escapeHtml(srv)}</span>
              <span class="mcp-server-count">${list.length} tools</span>
            </div>
            <button type="button" class="switch ${enabled ? "on" : ""}" data-srv="${escapeHtml(srv)}" data-en="${enabled ? "1" : "0"}" aria-label="Toggle ${escapeHtml(srv)}"></button>
          </div>`;
      })
      .join("");
    els.mcpPopover.innerHTML = `<div class="popover-head"><span class="popover-title">MCP Servers (${byServer.size})</span><span style="font-size:0.68rem;color:var(--text-faint);">${state.tools.filter((t) => t.enabled).length} enabled</span></div>${rows}`;
    els.mcpPopover.querySelectorAll(".switch[data-srv]").forEach((sw) => {
      sw.addEventListener("click", async () => {
        const srv = sw.dataset.srv;
        const next = sw.dataset.en !== "1";
        sw.classList.toggle("on", next);
        sw.dataset.en = next ? "1" : "0";
        try {
          await api.toggleServer(state.token, srv, next);
          toast(`${srv} ${next ? "enabled" : "disabled"}`, "ok");
          checkHealth();
        } catch (err) {
          sw.classList.toggle("on", !next);
          sw.dataset.en = !next ? "1" : "0";
          toast(`Toggle failed: ${err.message}`, "err");
        }
      });
    });
  } catch (err) {
    els.mcpPopover.innerHTML = `<div class="popover-head"><span class="popover-title">MCP Servers</span></div><div style="padding:12px;font-size:0.8rem;color:var(--danger-text);">${escapeHtml(err.message)}</div>`;
  }
}

// ==================== CONTROL & AUDIT DRAWER ====================
function openControlDrawer() {
  closePopovers();
  els.controlBackdrop.classList.remove("hidden");
  els.controlDrawer.classList.remove("hidden");
  loadControlDrawer();
}

function closeControlDrawer() {
  els.controlBackdrop.classList.add("hidden");
  els.controlDrawer.classList.add("hidden");
}

function setEmergencyStopUI(stopped) {
  state.emergencyStopped = Boolean(stopped);
  els.estopBtn.classList.toggle("engaged", state.emergencyStopped);
  els.estopBanner.classList.toggle("hidden", !state.emergencyStopped);
}

async function loadControlDrawer() {
  if (!state.token) {
    els.controlBody.innerHTML = `<div class="panel-section"><span style="font-size:0.84rem;color:var(--text-muted);">Connect a personal token in Settings to view Control status, paired devices, and tool audit logs.</span></div>`;
    return;
  }
  els.controlBody.innerHTML = `<div style="padding:12px;color:var(--text-muted);font-size:0.84rem;">Loading status…</div>`;
  try {
    const [st, dev, aud] = await Promise.all([
      api.controlStatus(state.token),
      api.listDevices(state.token),
      api.listAudit(state.token, 20),
    ]);
    setEmergencyStopUI(st.emergency_stopped);

    const devs = dev.devices || [];
    const logs = aud.items || [];
    const roots = st.allowed_roots || [];

    els.controlBody.innerHTML = `
      <div class="panel-section">
        <div class="panel-section-title">
          <span>Safety State</span>
          <span class="audit-status ${st.emergency_stopped ? "rejected" : "auto"}">${st.emergency_stopped ? "STOPPED" : "READY"}</span>
        </div>
        <div style="display:flex;justify-content:space-between;align-items:center;font-size:0.8rem;color:var(--text-secondary);">
          <span>Host control</span><strong style="color:var(--text);">${st.host_control_enabled ? "Enabled" : "Disabled"}</strong>
        </div>
        <div style="display:flex;justify-content:space-between;align-items:center;font-size:0.8rem;color:var(--text-secondary);">
          <span>Browser mode</span><strong style="color:var(--text);">${st.browser_headless ? "Headless" : "Visible"}</strong>
        </div>
        ${st.emergency_stopped
          ? `<button type="button" id="drawer-reset-estop" class="btn btn-sm btn-primary" style="margin-top:4px;">Reset Emergency Stop</button>`
          : ""}
      </div>

      <div class="panel-section">
        <div class="panel-section-title"><span>Allowed Sandbox Roots</span><span>${roots.length}</span></div>
        ${roots.length ? roots.map((r) => `<div class="root-chip">${escapeHtml(r)}</div>`).join("") : `<span style="font-size:0.78rem;color:var(--text-faint);">None configured</span>`}
      </div>

      <div class="panel-section">
        <div class="panel-section-title"><span>Paired Devices</span><span>${devs.length}</span></div>
        ${devs.length
          ? devs.map((d) => `
              <div class="device-row">
                <div>
                  <strong style="color:var(--text);">${escapeHtml(d.name)}</strong>
                  <div style="color:var(--text-faint);font-size:0.7rem;">${escapeHtml(d.platform)}</div>
                </div>
                <span class="audit-status ${d.status === "online" ? "auto" : ""}">${escapeHtml(d.status)}</span>
              </div>`).join("")
          : `<span style="font-size:0.78rem;color:var(--text-faint);">No mobile or remote devices registered yet.</span>`}
      </div>

      <div class="panel-section">
        <div class="panel-section-title"><span>Recent Tool Audit</span><span>${logs.length}</span></div>
        ${logs.length
          ? logs.map((a) => `
              <div class="audit-row">
                <span class="tier-badge tier-${Number(a.risk_tier ?? 0)}">T${Number(a.risk_tier ?? 0)}</span>
                <span class="audit-row-name" title="${escapeHtml(a.tool_name)}">${escapeHtml(a.tool_name)}</span>
                <span class="audit-status ${escapeHtml(a.approval_status)}">${escapeHtml(a.approval_status)}</span>
                <span class="mono" style="font-size:0.68rem;color:var(--text-faint);">${formatDuration(a.duration_ms ?? 0)}</span>
              </div>`).join("")
          : `<span style="font-size:0.78rem;color:var(--text-faint);">No tool executions logged yet.</span>`}
      </div>`;

    const resetBtn = $("drawer-reset-estop");
    if (resetBtn) resetBtn.addEventListener("click", handleResetEmergencyStop);
  } catch (err) {
    els.controlBody.innerHTML = `<div class="error-inline">${icon("alertCircle", "icon-sm")}<span>${escapeHtml(err.message)}</span></div>`;
  }
}

async function handleEmergencyStop() {
  if (state.streaming) stopGeneration();
  if (!state.token) {
    toast("Connect a personal token first", "err");
    openSettings();
    return;
  }
  try {
    const res = await api.emergencyStop(state.token);
    setEmergencyStopUI(true);
    toast(`Emergency stop engaged (${res.active_tasks_cancelled ?? 0} tasks halted)`, "err");
    openControlDrawer();
  } catch (err) {
    toast(`Emergency stop failed: ${err.message}`, "err");
  }
}

async function handleResetEmergencyStop() {
  if (!state.token) return;
  try {
    await api.resetEmergencyStop(state.token);
    setEmergencyStopUI(false);
    toast("Emergency stop reset — ready", "ok");
    if (!els.controlDrawer.classList.contains("hidden")) loadControlDrawer();
  } catch (err) {
    toast(`Reset failed: ${err.message}`, "err");
  }
}

// ==================== SETTINGS & TOKEN MODALS ====================
const permissionsPanel = createPermissionsPanel({
  root: els.permPanelRoot,
  getToken: () => state.token,
  toast,
  onEmergencyChanged: () => checkHealth(),
});

function switchSettingsTab(tab) {
  const isPerm = tab === "permissions";
  const isVoice = tab === "voice";
  const isNotif = tab === "notifications";
  els.settingsModalBox.classList.toggle("modal-wide", isPerm);
  els.settingsTabGeneral.classList.toggle("hidden", isPerm || isVoice || isNotif);
  els.settingsTabPermissions.classList.toggle("hidden", !isPerm);
  els.settingsTabVoice?.classList.toggle("hidden", !isVoice);
  els.settingsTabNotifications?.classList.toggle("hidden", !isNotif);
  if (isVoice) voiceAssistant?.load();
  if (isNotif) notificationCenter?.refresh();
  els.settingsModal.querySelectorAll(".modal-tab").forEach((btn) => {
    const active = btn.dataset.stab === tab;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", active ? "true" : "false");
  });
  if (isPerm) permissionsPanel.load({ silent: true });
}

function openSettings(tab = "general") {
  closePopovers();
  notificationCenter?.closePanel();
  els.settingsTokenInput.value = state.token;
  els.settingsSysPrompt.value = state.systemPrompt;
  els.settingsTemp.value = String(state.temperature);
  els.tempVal.textContent = String(state.temperature);
  els.settingsSteps.value = String(state.maxSteps);
  els.stepsVal.textContent = String(state.maxSteps);
  els.settingsModal.classList.remove("hidden");
  switchSettingsTab(tab);
  loadSettingsTelemetry();
}

function closeSettings() {
  state.systemPrompt = els.settingsSysPrompt.value;
  state.temperature = Number(els.settingsTemp.value);
  state.maxSteps = Number(els.settingsSteps.value);
  localStorage.setItem(STORAGE.sysPrompt, state.systemPrompt);
  localStorage.setItem(STORAGE.temperature, String(state.temperature));
  localStorage.setItem(STORAGE.maxSteps, String(state.maxSteps));
  els.settingsModal.classList.add("hidden");
}

async function loadSettingsTelemetry() {
  if (!state.token) {
    els.settingsMetricsWrap.classList.add("hidden");
    return;
  }
  try {
    const m = await api.metrics(state.token);
    els.settingsMetricsWrap.classList.remove("hidden");
    els.metricsRss.textContent = `${m.rss_mb ?? "–"} MB RSS`;
    const avgTtft = m.avg_ttft_ms != null ? formatDuration(m.avg_ttft_ms) : "–";
    const totalRuns = m.total_runs ?? m.run_count ?? 0;
    const hitRate = m.cache_stats?.health_llm?.hit_rate != null
      ? `${Math.round(m.cache_stats.health_llm.hit_rate * 100)}%`
      : "–";
    els.settingsMetrics.innerHTML = `
      <div class="kpi-mini"><div class="kpi-mini-label">7d Runs</div><div class="kpi-mini-val">${escapeHtml(totalRuns)}</div></div>
      <div class="kpi-mini"><div class="kpi-mini-label">Avg TTFT</div><div class="kpi-mini-val">${escapeHtml(avgTtft)}</div></div>
      <div class="kpi-mini"><div class="kpi-mini-label">Cache Hit</div><div class="kpi-mini-val">${escapeHtml(hitRate)}</div></div>`;
  } catch {
    els.settingsMetricsWrap.classList.add("hidden");
  }
}

async function openGenerateTokenFlow() {
  if (state.token) {
    const ok = confirm(
      "Generating a NEW token creates a fresh private account. Previous chats remain under your old token and will not appear here unless you re-paste it. Continue?"
    );
    if (!ok) return;
  }
  try {
    const d = await api.generateToken("web-user");
    els.genTokenVal.value = d.token;
    els.tokCopyBtn.textContent = "Copy Token";
    els.tokenModal.classList.remove("hidden");
  } catch (err) {
    toast(`Could not generate token: ${err.message}`, "err");
  }
}

function closeTokenModal() {
  els.tokenModal.classList.add("hidden");
}

function updateAuthUI() {
  if (state.identity) {
    els.sidebarAuthPill.textContent = state.identity.is_admin ? "Admin" : "Synced";
    els.sidebarAuthPill.className = "meta-pill ok";
    els.tokenIdentityBadge.textContent = `${state.identity.role} · ${state.identity.session_count ?? 0} chats`;
    els.adminNavLink.classList.toggle("hidden", !state.identity.is_admin);
  } else if (state.token) {
    els.sidebarAuthPill.textContent = "Invalid";
    els.sidebarAuthPill.className = "meta-pill";
    els.tokenIdentityBadge.textContent = "Token rejected (401)";
    els.adminNavLink.classList.add("hidden");
  } else {
    els.sidebarAuthPill.textContent = "Guest";
    els.sidebarAuthPill.className = "meta-pill";
    els.tokenIdentityBadge.textContent = "Not set";
    els.adminNavLink.classList.add("hidden");
  }
}

async function refreshIdentity() {
  if (!state.token) {
    state.identity = null;
    loadPins();
    updateAuthUI();
    notificationCenter?.setToken("");
    return;
  }
  try {
    state.identity = await api.tokenIdentity(state.token);
  } catch {
    state.identity = null;
  }
  loadPins();
  updateAuthUI();
  notificationCenter?.setToken(state.token);
}

// ==================== HEALTH POLLING ====================
async function checkHealth() {
  if (document.hidden) return;
  try {
    const d = await api.health();
    state.health = d;
    updateModelDisplay();
    const n = d.active_mcp_servers ?? 0;
    els.mcpDot.className = "status-dot " + (n > 0 ? "ok" : "warn");
    els.mcpLabel.textContent = `MCP · ${n}`;
    els.composerFootnote.textContent = d.llm_reachable === false
      ? "Local LLM appears offline — start Ollama to chat."
      : "";
  } catch {
    state.health = null;
    els.modelDot.className = "status-dot err";
    els.mcpDot.className = "status-dot err";
    els.mcpLabel.textContent = "Offline";
    els.composerFootnote.textContent = "Unable to reach LiteAgent Hub.";
  }
}

// ==================== EVENT WIRING ====================
function bindEvents() {
  els.sidebarCollapseBtn.addEventListener("click", toggleSidebar);
  els.sidebarToggleBtn.addEventListener("click", toggleSidebar);
  els.sessionsBtn.addEventListener("click", toggleSidebar);
  els.sidebarBackdrop.addEventListener("click", closeMobileSidebar);
  window.addEventListener("resize", applySidebarState);

  els.brandHome.addEventListener("click", (e) => {
    e.preventDefault();
    startNewChat();
  });
  els.newChatBtn.addEventListener("click", startNewChat);

  els.searchInput.addEventListener("input", () => {
    state.searchQuery = els.searchInput.value;
    renderSessions();
  });
  els.searchClear.addEventListener("click", () => {
    state.searchQuery = "";
    els.searchInput.value = "";
    renderSessions();
    els.searchInput.focus();
  });

  els.themeQuickBtn.addEventListener("click", () => {
    const current = resolveTheme(state.themePref);
    applyTheme(current === "dark" ? "light" : "dark");
  });
  els.themeSegment.querySelectorAll("button").forEach((btn) => {
    btn.addEventListener("click", () => applyTheme(btn.dataset.themePref));
  });
  window.matchMedia("(prefers-color-scheme: light)").addEventListener("change", () => {
    if (state.themePref === "system") applyTheme("system");
  });

  els.modelBtn.addEventListener("click", () => openModelPopover(els.modelBtn));
  els.composerModelChip.addEventListener("click", () => openModelPopover(els.composerModelChip));
  els.mcpBtn.addEventListener("click", openMcpPopover);

  document.addEventListener("click", (e) => {
    if (
      !e.target.closest("#model-popover") &&
      !e.target.closest("#model-btn") &&
      !e.target.closest("#composer-model-chip") &&
      !e.target.closest("#mcp-popover") &&
      !e.target.closest("#mcp-btn")
    ) {
      closePopovers();
    }
  });

  els.controlBtn.addEventListener("click", openControlDrawer);
  els.controlBackdrop.addEventListener("click", closeControlDrawer);
  els.controlCloseBtn.addEventListener("click", closeControlDrawer);
  els.controlRefreshBtn.addEventListener("click", loadControlDrawer);
  els.estopBtn.addEventListener("click", handleEmergencyStop);
  els.estopBannerReset.addEventListener("click", handleResetEmergencyStop);

  els.settingsBtn.addEventListener("click", () => openSettings("general"));
  els.settingsModal.querySelectorAll(".modal-tab").forEach((btn) => {
    btn.addEventListener("click", () => switchSettingsTab(btn.dataset.stab));
  });
  els.settingsCloseBtn.addEventListener("click", closeSettings);
  els.settingsDoneBtn.addEventListener("click", closeSettings);
  els.settingsModal.addEventListener("click", (e) => {
    if (e.target === els.settingsModal) closeSettings();
  });
  els.settingsTemp.addEventListener("input", () => { els.tempVal.textContent = els.settingsTemp.value; });
  els.settingsSteps.addEventListener("input", () => { els.stepsVal.textContent = els.settingsSteps.value; });

  els.settingsTokenSave.addEventListener("click", async () => {
    const next = els.settingsTokenInput.value.trim();
    state.token = next;
    localStorage.setItem(STORAGE.token, next);
    state.sessionId = null;
    await refreshIdentity();
    await refreshSessions();
    renderWelcome();
    loadSettingsTelemetry();
    toast(state.identity ? "Token saved & verified" : "Token saved (could not verify)", state.identity ? "ok" : "err");
  });
  els.settingsGenToken.addEventListener("click", openGenerateTokenFlow);
  els.settingsTokenClear.addEventListener("click", () => {
    state.token = "";
    state.identity = null;
    state.sessionId = null;
    localStorage.removeItem(STORAGE.token);
    els.settingsTokenInput.value = "";
    updateAuthUI();
    notificationCenter?.setToken("");
    renderSessions();
    renderWelcome();
    els.settingsMetricsWrap.classList.add("hidden");
    toast("Signed out", "info");
  });

  els.tokCopyBtn.addEventListener("click", () => copyText(els.genTokenVal.value, els.tokCopyBtn));
  els.tokUseBtn.addEventListener("click", async () => {
    const t = els.genTokenVal.value.trim();
    state.token = t;
    localStorage.setItem(STORAGE.token, t);
    els.settingsTokenInput.value = t;
    state.sessionId = null;
    closeTokenModal();
    await refreshIdentity();
    await refreshSessions();
    renderWelcome();
    toast("Personal token saved", "ok");
  });
  els.tokCloseBtn.addEventListener("click", closeTokenModal);
  els.tokXBtn.addEventListener("click", closeTokenModal);
  els.tokenModal.addEventListener("click", (e) => {
    if (e.target === els.tokenModal) closeTokenModal();
  });

  // Composer
  els.prompt.addEventListener("input", () => { autoGrowPrompt(); updateSendEnabled(); });
  els.prompt.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      if (!state.streaming && els.prompt.value.trim()) els.composerForm.requestSubmit();
    }
  });
  els.prompt.addEventListener("paste", (e) => {
    const items = e.clipboardData?.files;
    if (items && items.length) addImageFiles(items);
  });

  els.attachBtn.addEventListener("click", () => els.fileInput.click());
  els.fileInput.addEventListener("change", () => {
    if (els.fileInput.files) addImageFiles(els.fileInput.files);
    els.fileInput.value = "";
  });

  els.composerForm.addEventListener("dragover", (e) => {
    e.preventDefault();
    els.composerForm.classList.add("drag-over");
  });
  els.composerForm.addEventListener("dragleave", () => els.composerForm.classList.remove("drag-over"));
  els.composerForm.addEventListener("drop", (e) => {
    e.preventDefault();
    els.composerForm.classList.remove("drag-over");
    if (e.dataTransfer?.files) addImageFiles(e.dataTransfer.files);
  });

  els.stopBtn.addEventListener("click", stopGeneration);
  els.composerForm.addEventListener("submit", (e) => {
    e.preventDefault();
    const text = els.prompt.value;
    const imgs = [...state.attachments];
    els.prompt.value = "";
    state.attachments = [];
    autoGrowPrompt();
    updateAttachStrip();
    updateSendEnabled();
    submitPrompt(text, imgs);
  });

  els.chatScroll.addEventListener("scroll", updateScrollFab, { passive: true });
  els.scrollBottomBtn.addEventListener("click", () => scrollToBottom(true));

  // Global keyboard shortcuts
  document.addEventListener("keydown", (e) => {
    const mod = e.ctrlKey || e.metaKey;
    if (mod && e.key.toLowerCase() === "k") {
      e.preventDefault();
      if (state.sidebarCollapsed && !isMobileViewport()) toggleSidebar();
      if (isMobileViewport()) {
        els.app.classList.add("sidebar-mobile-open");
        els.sidebarBackdrop.classList.add("visible");
      }
      els.searchInput.focus();
    } else if (mod && e.shiftKey && e.key.toLowerCase() === "o") {
      e.preventDefault();
      startNewChat();
    } else if (e.key === "Escape") {
      closePopovers();
      notificationCenter?.closePanel();
      closeControlDrawer();
      closeSettings();
      closeTokenModal();
      profileWidget?.close();
      closeMobileSidebar();
    }
  });

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) checkHealth();
  });
}

function startNewChat() {
  if (state.streaming) stopGeneration();
  state.sessionId = null;
  closeMobileSidebar();
  renderWelcome();
  renderSessions();
  els.prompt.focus();
}

let profileWidget = null;
let voiceAssistant = null;
let voiceOverlay = null;
let notificationCenter = null;

// ==================== BOOT ====================
async function boot() {
  hydrateIcons();
  applyTheme(state.themePref);
  applySidebarState();
  bindEvents();
  updateModelDisplay();
  renderWelcome();
  void (async () => {
    const apkHref = apiUrl("/download/android");
    const sideLink = $("download-apk-link");
    if (sideLink) sideLink.setAttribute("href", apkHref);
    try {
      const r = await fetch(apiUrl("/api/v1/downloads/android/info"));
      if (!r.ok) return;
      const info = await r.json();
      const pill = $("apk-size-pill");
      const heroBtn = $("la-download-apk-btn");
      if (info.available && info.size_mb > 0) {
        if (pill) pill.textContent = `${info.size_mb} MB`;
        if (heroBtn) heroBtn.title = `Download LiteAgent Android APK (${info.size_mb} MB, ${info.arch})`;
        if (sideLink) sideLink.title = `Download LiteAgent Android APK (${info.size_mb} MB, ${info.arch})`;
      } else {
        if (pill) pill.textContent = "Soon";
      }
    } catch {}
  })();
  notificationCenter = createNotificationCenter({
    api,
    icon,
    escapeHtml,
    toast,
    getToken: () => state.token,
    onNavigate: async (item) => {
      if (item?.related_chat_id) {
        await selectSession(item.related_chat_id);
        closeMobileSidebar();
      } else if (item?.related_task_id) {
        openControlDrawer();
      }
    },
    onOpenSettings: (tab) => openSettings(tab),
  });
  profileWidget = createDeveloperProfileWidget({
    buttonEl: $("profile-btn"),
    modalEl: $("profile-modal"),
    bodyEl: $("profile-modal-body"),
    closeBtn: $("profile-close-btn"),
  });
  voiceAssistant = createVoiceAssistant({
    getToken: () => state.token,
    micBtn: els.voiceMicBtn,
    statusPill: els.voiceStatePill,
    settingsRoot: els.voicePanelRoot,
    toast,
    onCommand: (text) => {
      if (voiceOverlay?.handleRecognizedCommand(text)) return;
      if (state.streaming) stopGeneration();
      submitPrompt(text, []);
    },
  });
  voiceOverlay = createVoiceOverlay({
    fabEl: $("voice-fab"),
    voiceAssistant,
    getToken: () => state.token,
    getSessionId: () => state.sessionId,
    setSessionId: (sid) => { state.sessionId = sid; },
    getModelOverride: () => state.modelOverride,
    getMaxSteps: () => state.maxSteps,
    getTemperature: () => state.temperature,
    toast,
    onHistoryRefresh: () => { refreshSessions(); if (state.sessionId) selectSession(state.sessionId); },
  });

  // Wire collapsible Right Assistant Rail buttons (zero dead controls)
  const rail = $("right-rail");
  if (rail) {
    rail.querySelectorAll("[data-rr-action]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const act = btn.dataset.rrAction;
        if (act === "chat") {
          els.prompt.focus();
        } else if (act === "voice") {
          voiceOverlay?.open({ autoListen: true });
        } else if (act === "settings") {
          openSettings();
        }
      });
    });
    rail.querySelectorAll("[data-rr-prompt]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const text = btn.dataset.rrPrompt;
        if (!text) return;
        els.prompt.value = text;
        autoGrowPrompt();
        updateSendEnabled();
        els.composerForm.requestSubmit();
      });
    });
  }

  await Promise.all([checkHealth(), refreshIdentity()]);
  await refreshSessions();
  voiceAssistant.load({ render: false });
  if (state.token) {
    api.controlStatus(state.token).then((s) => setEmergencyStopUI(s.emergency_stopped)).catch(() => {});
  }
  setInterval(checkHealth, 15000);
}

boot();
