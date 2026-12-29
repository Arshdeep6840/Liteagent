// Persistent, multi-device Notification Center for LiteAgent Web.
// - Lists/filters/reads/clears notifications via protected /api/v1/notifications
// - Streams live per-user events over authenticated SSE with reconnect + resync
// - Surfaces browser/system notifications, an in-app chime, and approval actions
import { apiUrl, getApiBase } from "./config.js";

const DEVICE_KEY_STORAGE = "liteagent_notification_device_key";

const PREF_GROUPS = [
  {
    title: "Events",
    rows: [
      { key: "chat_completion", label: "Chat completed", desc: "When an AI response finishes" },
      { key: "task_approval", label: "Task approvals", desc: "Approval requests, expiry, approve/reject results" },
      { key: "task_completion", label: "Task completed", desc: "Background jobs, workflows, and ready outputs" },
      { key: "task_failure", label: "Task failed / cancelled", desc: "Errors, timeouts, and cancellations" },
    ],
  },
  {
    title: "Delivery channels",
    rows: [
      { key: "browser_push", label: "Browser push", desc: "Native browser notifications while LiteAgent is open" },
      { key: "desktop_push", label: "Desktop notifications", desc: "System notifications on desktop browsers" },
      { key: "mobile_push", label: "Mobile push", desc: "Push to paired Android/iOS devices (requires FCM setup)" },
      { key: "sound_enabled", label: "Notification sound", desc: "Play a soft chime for new notifications" },
    ],
  },
];

const DEFAULT_PREFS = {
  chat_completion: true,
  task_approval: true,
  task_completion: true,
  task_failure: true,
  browser_push: true,
  desktop_push: true,
  mobile_push: true,
  sound_enabled: true,
};

function getOrCreateDeviceKey() {
  try {
    let key = localStorage.getItem(DEVICE_KEY_STORAGE);
    if (!key) {
      key = `web-${(crypto?.randomUUID?.() || `${Date.now()}-${Math.random().toString(36).slice(2)}`)}`;
      localStorage.setItem(DEVICE_KEY_STORAGE, key);
    }
    return key;
  } catch {
    return `web-${Date.now()}`;
  }
}

function randomNonce() {
  try {
    if (globalThis.crypto?.randomUUID) return crypto.randomUUID();
  } catch {}
  return `web-${Date.now()}-${Math.random().toString(36).slice(2, 12)}`;
}

function formatNotifTime(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const now = new Date();
  const sameDay = d.toDateString() === now.toDateString();
  if (sameDay) {
    return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  }
  const sameYear = d.getFullYear() === now.getFullYear();
  return d.toLocaleDateString([], {
    ...(sameYear ? {} : { year: "numeric" }),
    month: "short",
    day: "numeric",
  }) + " " + d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

function iconForNotification(item) {
  const type = String(item?.notification_type || "");
  const category = String(item?.category || "");
  if (category === "approval" || type.startsWith("approval_")) return "shieldAlert";
  if (type === "task_failed" || type === "task_cancelled" || type.startsWith("task_fail")) return "alertCircle";
  if (category === "task" || type.startsWith("task_") || type === "job_completed" || type === "workflow_completed" || type === "output_ready") return "activity";
  if (category === "chat" || type.startsWith("chat_")) return "message";
  return "bell";
}

function categoryLabel(category) {
  const c = String(category || "system");
  if (c === "chat") return "Chat";
  if (c === "approval") return "Approval";
  if (c === "task") return "Task";
  return "System";
}

export function createNotificationCenter({
  api,
  icon,
  escapeHtml,
  toast,
  getToken,
  onNavigate,
  onOpenSettings,
}) {
  const ui = {
    btn: document.getElementById("notif-btn"),
    badge: document.getElementById("notif-badge"),
    popover: document.getElementById("notif-popover"),
    unreadLabel: document.getElementById("notif-unread-label"),
    markAllBtn: document.getElementById("notif-mark-all-btn"),
    clearAllBtn: document.getElementById("notif-clear-all-btn"),
    prefsBtn: document.getElementById("notif-preferences-btn"),
    list: document.getElementById("notif-list"),
    status: document.getElementById("notif-status"),
    enableBrowserBtn: document.getElementById("notif-enable-browser-btn"),
    prefsRoot: document.getElementById("notification-prefs-root"),
    filters: [...document.querySelectorAll(".notif-filter")],
  };

  const state = {
    token: "",
    activeToken: "",
    filter: "all",
    items: [],
    unreadCount: 0,
    prefs: { ...DEFAULT_PREFS },
    prefsLoaded: false,
    panelOpen: false,
    stopped: true,
    streamGeneration: 0,
    abortCtrl: null,
    reconnectTimer: null,
    reconnectDelay: 1000,
    seenIds: new Set(),
    notifiedIds: new Set(),
    resolvingApprovals: new Set(),
    statusText: "",
    connecting: false,
    deviceRegisteredFor: "",
    deviceKey: getOrCreateDeviceKey(),
  };

  // ---------------------------------------------------------------- audio

  let audioCtx = null;
  function playChime() {
    if (!state.prefs.sound_enabled) return;
    try {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      if (!Ctx) return;
      if (!audioCtx) audioCtx = new Ctx();
      if (audioCtx.state === "suspended") audioCtx.resume().catch(() => {});
      const now = audioCtx.currentTime;
      const notes = [880, 1174.66];
      notes.forEach((freq, idx) => {
        const osc = audioCtx.createOscillator();
        const gain = audioCtx.createGain();
        osc.type = "sine";
        osc.frequency.value = freq;
        gain.gain.setValueAtTime(0.0001, now + idx * 0.09);
        gain.gain.exponentialRampToValueAtTime(0.06, now + idx * 0.09 + 0.015);
        gain.gain.exponentialRampToValueAtTime(0.0001, now + idx * 0.09 + 0.18);
        osc.connect(gain);
        gain.connect(audioCtx.destination);
        osc.start(now + idx * 0.09);
        osc.stop(now + idx * 0.09 + 0.2);
      });
    } catch {
      // Audio may be blocked before a user gesture; never break notifications.
    }
  }

  // -------------------------------------------------------------- helpers

  function setStatus(text, kind = "") {
    state.statusText = text;
    if (!ui.status) return;
    ui.status.textContent = text;
    ui.status.dataset.kind = kind;
  }

  function matchesFilter(item, filter = state.filter) {
    if (filter === "all") return true;
    if (filter === "unread") return !item.is_read;
    if (filter === "chat") return item.category === "chat";
    if (filter === "approvals") return item.category === "approval";
    return true;
  }

  function recomputeUnreadFromItems() {
    // Only authoritative when the current list is unfiltered and complete; otherwise
    // callers should rely on server-provided unread_count values.
    if (state.filter !== "all") return state.unreadCount;
    return state.items.filter((i) => !i.is_read).length;
  }

  function sortItems() {
    state.items.sort((a, b) => (Date.parse(b.created_at) || 0) - (Date.parse(a.created_at) || 0));
  }

  function renderCounts() {
    const count = Math.max(0, Number(state.unreadCount) || 0);
    if (ui.badge) {
      ui.badge.textContent = count > 99 ? "99+" : String(count);
      ui.badge.classList.toggle("hidden", count <= 0);
    }
    if (ui.unreadLabel) {
      ui.unreadLabel.textContent = `${count} unread`;
      ui.unreadLabel.classList.toggle("hidden", count <= 0);
    }
    if (ui.btn) {
      ui.btn.classList.toggle("has-unread", count > 0);
      ui.btn.title = count > 0 ? `${count} unread notifications` : "Notifications";
    }
  }

  function renderFilters() {
    ui.filters.forEach((btn) => {
      const active = btn.dataset.nfilter === state.filter;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
    });
  }

  function isPendingApproval(item) {
    if (!item || item.category !== "approval") return false;
    const type = String(item.notification_type || "");
    if (type !== "approval_required" && type !== "approval_expiring") return false;
    const meta = item.metadata || {};
    if (!meta.approval_id) return false;
    const actions = Array.isArray(meta.actions) ? meta.actions : Array.isArray(item.actions) ? item.actions : [];
    if (!actions.includes("approve") && !actions.includes("reject")) return false;
    const resolved = String(item.status || "").toLowerCase();
    if (["approved", "rejected", "modified", "expired", "timeout", "resolved", "cancelled"].includes(resolved)) {
      return false;
    }
    return !state.resolvingApprovals.has(String(meta.approval_id));
  }

  function renderList() {
    if (!ui.list) return;
    if (!state.token) {
      ui.list.innerHTML = `<div class="notif-empty">${icon("bell", "icon-sm")}<br/>Connect a personal token in Settings to receive notifications across your devices.</div>`;
      return;
    }
    const visible = state.items.filter((i) => matchesFilter(i));
    if (!visible.length) {
      const label = state.filter === "all" ? "No notifications yet." :
        state.filter === "unread" ? "You're all caught up - no unread notifications." :
        state.filter === "chat" ? "No chat completion notifications yet." :
        "No approval notifications yet.";
      ui.list.innerHTML = `<div class="notif-empty">${icon("bell", "icon-sm")}<br/>${escapeHtml(label)}</div>`;
      return;
    }
    ui.list.innerHTML = visible
      .map((item) => {
        const meta = item.metadata || {};
        const category = String(item.category || "system");
        const pending = isPendingApproval(item);
        const type = String(item.notification_type || "");
        const itemActions = [];
        if (pending && type !== "approval_expiring") {
          itemActions.push(`<button type="button" class="notif-item-btn danger" data-nact="reject" data-nid="${escapeHtml(item.id)}">Reject</button>`);
          itemActions.push(`<button type="button" class="notif-item-btn primary" data-nact="approve" data-nid="${escapeHtml(item.id)}">Approve</button>`);
        }
        if (!item.is_read) {
          itemActions.push(`<button type="button" class="notif-item-btn" data-nact="read" data-nid="${escapeHtml(item.id)}" title="Mark read" aria-label="Mark read">${icon("check", "icon-xs")}</button>`);
        }
        itemActions.push(`<button type="button" class="notif-item-btn" data-nact="delete" data-nid="${escapeHtml(item.id)}" title="Delete notification" aria-label="Delete notification">${icon("x", "icon-xs")}</button>`);
        return `
          <div class="notif-item ${item.is_read ? "" : "unread"}" data-nid="${escapeHtml(item.id)}" role="listitem" tabindex="0">
            <span class="notif-icon ${escapeHtml(category)}">${icon(iconForNotification(item), "icon-sm")}</span>
            <div class="notif-body">
              <div class="notif-title-row">
                <span class="notif-title">${escapeHtml(item.title || "Notification")}</span>
                <span class="notif-time" title="${escapeHtml(item.created_at || "")}">${escapeHtml(formatNotifTime(item.created_at))}</span>
              </div>
              ${item.message ? `<div class="notif-msg">${escapeHtml(item.message)}</div>` : ""}
              <div class="notif-meta-row">
                <span class="notif-cat-badge">${escapeHtml(categoryLabel(category))}</span>
                ${pending ? `<span class="notif-cat-badge">Awaiting decision</span>` : ""}
                <span class="notif-item-actions">${itemActions.join("")}</span>
              </div>
            </div>
          </div>`;
      })
      .join("");
  }

  function renderEnableButton() {
    if (!ui.enableBrowserBtn) return;
    const supported = typeof window !== "undefined" && "Notification" in window;
    if (!supported) {
      ui.enableBrowserBtn.textContent = "Browser alerts unsupported";
      ui.enableBrowserBtn.disabled = true;
      return;
    }
    const perm = Notification.permission;
    if (perm === "granted") {
      ui.enableBrowserBtn.textContent = "Browser alerts enabled";
      ui.enableBrowserBtn.disabled = true;
    } else if (perm === "denied") {
      ui.enableBrowserBtn.textContent = "Alerts blocked in browser";
      ui.enableBrowserBtn.disabled = true;
    } else {
      ui.enableBrowserBtn.textContent = "Enable browser alerts";
      ui.enableBrowserBtn.disabled = !state.token;
    }
  }

  function renderPrefs() {
    renderEnableButton();
    if (!ui.prefsRoot) return;
    if (!state.token) {
      ui.prefsRoot.innerHTML = `<div class="notif-empty">Connect a personal token to sync notification preferences across your devices.</div>`;
      return;
    }
    const perm = (typeof window !== "undefined" && "Notification" in window)
      ? Notification.permission
      : "unsupported";
    const permText = perm === "granted" ? "granted" : perm === "denied" ? "blocked in browser settings" : "not yet enabled";
    const groupsHtml = PREF_GROUPS.map((group) => `
      <div class="notif-pref-group-title">${escapeHtml(group.title)}</div>
      <div class="notif-prefs-grid">
        ${group.rows.map((row) => `
          <div class="notif-pref-row">
            <span class="notif-pref-label">
              <span>${escapeHtml(row.label)}</span>
              <small>${escapeHtml(row.desc)}${row.key === "browser_push" ? ` (permission: ${escapeHtml(permText)})` : ""}</small>
            </span>
            <button type="button" class="switch ${state.prefs[row.key] ? "on" : ""}" role="switch" aria-checked="${state.prefs[row.key] ? "true" : "false"}" aria-label="${escapeHtml(row.label)}" data-npref="${escapeHtml(row.key)}"></button>
          </div>`).join("")}
      </div>`).join("");
    ui.prefsRoot.innerHTML = `
      ${groupsHtml}
      <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:12px;align-items:center;">
        <button type="button" id="notif-prefs-enable-browser" class="btn btn-sm btn-secondary">Enable Browser Alerts</button>
        <button type="button" id="notif-prefs-retry-btn" class="btn btn-sm btn-ghost">Retry failed deliveries</button>
        <span style="font-size:0.72rem;color:var(--text-faint);line-height:1.4;">
          Preferences sync to Web, Desktop, and Mobile devices using the same personal token. Background mobile push requires FCM credentials on the Hub.
        </span>
      </div>`;
    ui.prefsRoot.querySelectorAll("[data-npref]").forEach((sw) => {
      sw.addEventListener("click", () => togglePref(sw.dataset.npref));
    });
    document.getElementById("notif-prefs-enable-browser")?.addEventListener("click", enableBrowserAlerts);
    document.getElementById("notif-prefs-retry-btn")?.addEventListener("click", retryDeliveries);
  }

  function renderAll() {
    renderCounts();
    renderFilters();
    renderList();
    renderPrefs();
  }

  // ------------------------------------------------------------- mutations

  function applyReadState(item, isRead, readAt = null) {
    if (!item) return;
    const wasRead = Boolean(item.is_read);
    item.is_read = Boolean(isRead);
    item.read_at = isRead ? (readAt || new Date().toISOString()) : null;
    if (wasRead !== item.is_read) {
      if (item.is_read) state.unreadCount = Math.max(0, state.unreadCount - 1);
      else state.unreadCount += 1;
    }
  }

  async function markRead(item) {
    if (!item || item.is_read) return;
    applyReadState(item, true);
    renderCounts();
    if (matchesFilter(item)) renderList();
    const token = state.activeToken;
    if (!token) return;
    try {
      await api.markNotificationRead(token, item.id, true);
    } catch (err) {
      if (err.status === 404) return;
      // Keep local optimistic state; reconnect resync corrects any mismatch.
    }
  }

  async function markAllRead() {
    const token = state.activeToken;
    if (!token) return;
    try {
      const res = await api.markAllNotificationsRead(token);
      state.items.forEach((item) => { item.is_read = true; if (!item.read_at) item.read_at = new Date().toISOString(); });
      state.unreadCount = Number(res?.unread_count ?? 0);
      renderCounts();
      renderList();
      toast(`Marked ${res?.updated ?? 0} notification${(res?.updated ?? 0) === 1 ? "" : "s"} read`, "ok");
    } catch (err) {
      toast(`Mark all read failed: ${err.message}`, "err");
    }
  }

  async function clearAll() {
    const token = state.activeToken;
    if (!token) return;
    try {
      const res = await api.clearNotifications(token, { onlyRead: false });
      state.items = [];
      state.unreadCount = Number(res?.unread_count ?? 0);
      renderCounts();
      renderList();
      toast(`Cleared ${res?.deleted ?? 0} notification${(res?.deleted ?? 0) === 1 ? "" : "s"}`, "ok");
    } catch (err) {
      toast(`Clear notifications failed: ${err.message}`, "err");
    }
  }

  async function deleteOne(item) {
    if (!item) return;
    const token = state.activeToken;
    if (!token) return;
    try {
      const res = await api.deleteNotification(token, item.id);
      state.items = state.items.filter((i) => i.id !== item.id);
      state.unreadCount = Number(res?.unread_count ?? Math.max(0, state.unreadCount - (item.is_read ? 0 : 1)));
      renderCounts();
      renderList();
    } catch (err) {
      if (err.status === 404) {
        state.items = state.items.filter((i) => i.id !== item.id);
        renderList();
        return;
      }
      toast(`Delete failed: ${err.message}`, "err");
    }
  }

  async function decideFromNotification(item, decision) {
    const token = state.activeToken;
    const approvalId = String(item?.metadata?.approval_id || "");
    if (!token || !approvalId) return;
    if (state.resolvingApprovals.has(approvalId)) return;
    state.resolvingApprovals.add(approvalId);
    renderList();
    try {
      await api.decideApproval(token, approvalId, decision, null, randomNonce());
      item.status = decision === "approve" ? "approved" : "rejected";
      item.metadata = {
        ...(item.metadata || {}),
        actions: [],
        approval_resolved: decision,
      };
      applyReadState(item, true);
      renderCounts();
      renderList();
      toast(
        decision === "approve"
          ? `Approved ${item.metadata?.tool_name || "tool action"}`
          : `Rejected ${item.metadata?.tool_name || "tool action"}`,
        decision === "approve" ? "ok" : "info"
      );
      api.markNotificationRead(token, item.id, true).catch(() => {});
    } catch (err) {
      if (err.status === 404 || err.status === 409) {
        item.metadata = { ...(item.metadata || {}), actions: [] };
      } else {
        toast(`Approval ${decision} failed: ${err.message}`, "err");
      }
    } finally {
      state.resolvingApprovals.delete(approvalId);
      renderList();
    }
  }

  async function openNavigation(item) {
    if (!item) return;
    closePanel();
    await markRead(item);
    if (typeof onNavigate === "function") {
      try {
        await onNavigate(item);
      } catch {}
    }
  }

  async function togglePref(key) {
    const token = state.activeToken;
    const next = !state.prefs[key];
    if (key === "browser_push" && next) {
      const ok = await requestBrowserPermission();
      if (!ok) {
        // Still allow saving intent but inform user permission is required.
        toast("Browser notifications permission was not granted", "info");
      }
    }
    state.prefs = { ...state.prefs, [key]: next };
    renderPrefs();
    if (!token) return;
    try {
      const saved = await api.updateNotificationPreferences(token, { [key]: next });
      state.prefs = { ...state.prefs, ...saved };
      state.prefsLoaded = true;
      renderPrefs();
    } catch (err) {
      state.prefs = { ...state.prefs, [key]: !next };
      renderPrefs();
      toast(`Preference update failed: ${err.message}`, "err");
    }
  }

  async function requestBrowserPermission() {
    if (typeof window === "undefined" || !("Notification" in window)) {
      toast("Browser notifications are not supported here", "err");
      return false;
    }
    if (Notification.permission === "granted") return true;
    if (Notification.permission === "denied") {
      toast("Notifications are blocked in browser settings", "err");
      return false;
    }
    try {
      const perm = await Notification.requestPermission();
      renderEnableButton();
      renderPrefs();
      return perm === "granted";
    } catch {
      return false;
    }
  }

  async function enableBrowserAlerts() {
    const ok = await requestBrowserPermission();
    renderEnableButton();
    renderPrefs();
    if (!ok) {
      toast("Browser notifications permission not granted", "err");
      return;
    }
    if (!state.prefs.browser_push) {
      state.prefs.browser_push = true;
      renderPrefs();
      const token = state.activeToken;
      if (token) {
        api.updateNotificationPreferences(token, { browser_push: true }).catch(() => {});
      }
    }
    toast("Browser notifications enabled", "ok");
  }

  async function retryDeliveries() {
    const token = state.activeToken;
    if (!token) return;
    try {
      const res = await api.retryNotificationDeliveries(token);
      toast(`Retried ${res.processed} delivery${res.processed === 1 ? "" : "s"} (${res.sent} sent, ${res.failed} failed)`, res.failed ? "info" : "ok");
    } catch (err) {
      toast(`Retry failed: ${err.message}`, "err");
    }
  }

  // ----------------------------------------------------------- live alerts

  function alertUser(item) {
    if (!item || item.is_read) return;
    if (state.notifiedIds.has(item.id)) return;
    state.notifiedIds.add(item.id);
    const allowBrowser = state.prefs.browser_push || state.prefs.desktop_push;
    let nativeShown = false;
    if (allowBrowser && typeof window !== "undefined" && "Notification" in window && Notification.permission === "granted") {
      try {
        const n = new Notification(item.title || "LiteAgent", {
          body: item.message || "",
          tag: `liteagent-${item.id}`,
          icon: "/favicon.ico",
          silent: true,
        });
        n.onclick = () => {
          try { window.focus(); } catch {}
          n.close?.();
          openNavigation(item);
        };
        nativeShown = true;
      } catch {
        nativeShown = false;
      }
    }
    if (state.prefs.sound_enabled) playChime();
    if (!nativeShown && !state.panelOpen) {
      const prefix = item.title ? `${item.title}: ` : "";
      const text = `${prefix}${item.message || ""}`.trim() || "New notification";
      toast(text.slice(0, 160), "info");
    }
  }

  // ------------------------------------------------------------ SSE stream

  function stopStream() {
    state.streamGeneration += 1;
    state.connecting = false;
    if (state.reconnectTimer) {
      clearTimeout(state.reconnectTimer);
      state.reconnectTimer = null;
    }
    if (state.abortCtrl) {
      try { state.abortCtrl.abort(); } catch {}
      state.abortCtrl = null;
    }
  }

  function scheduleReconnect(generation) {
    if (state.stopped || generation !== state.streamGeneration) return;
    if (!state.activeToken || state.activeToken !== state.token) return;
    setStatus(`Reconnecting in ${Math.round(state.reconnectDelay / 1000)}s...`, "warn");
    state.reconnectTimer = setTimeout(() => {
      state.reconnectTimer = null;
      startStream();
    }, state.reconnectDelay);
    state.reconnectDelay = Math.min(state.reconnectDelay * 2, 15000);
  }

  function parseSseBlock(block) {
    let event = "message";
    let dataLines = [];
    for (const rawLine of block.split(/\r?\n/)) {
      if (!rawLine || rawLine.startsWith(":")) continue;
      if (rawLine.startsWith("event:")) event = rawLine.slice(6).trim();
      else if (rawLine.startsWith("data:")) dataLines.push(rawLine.slice(5).trimStart());
    }
    if (!dataLines.length) return null;
    const raw = dataLines.join("\n");
    try {
      return { event, data: JSON.parse(raw) };
    } catch {
      return null;
    }
  }

  function handleStreamEvent(event, data) {
    if (!data || typeof data !== "object") return;
    if (event === "connected") {
      if (typeof data.unread_count === "number") {
        state.unreadCount = data.unread_count;
      }
      setStatus("Live", "ok");
      renderCounts();
      return;
    }
    if (event === "notification") {
      mergeNotification(data, { live: true });
      return;
    }
    if (event === "notification_preferences") {
      state.prefs = { ...DEFAULT_PREFS, ...data };
      state.prefsLoaded = true;
      renderPrefs();
      return;
    }
    if (event === "notification_updated") {
      const id = String(data.id || "");
      const existing = state.items.find((i) => i.id === id);
      if (existing) {
        Object.assign(existing, data);
      } else if (matchesFilter({ ...data, category: data.category || "system" })) {
        state.items.unshift({ ...data });
        if (data.id) state.seenIds.add(String(data.id));
        sortItems();
      }
      if (typeof data.unread_count === "number") state.unreadCount = data.unread_count;
      renderCounts();
      renderList();
      return;
    }
    if (event === "notifications_read_all") {
      state.items.forEach((item) => { item.is_read = true; item.read_at = item.read_at || new Date().toISOString(); });
      state.unreadCount = Number(data.unread_count ?? 0);
      renderCounts();
      renderList();
      return;
    }
    if (event === "notifications_cleared") {
      state.items = [];
      state.unreadCount = Number(data.unread_count ?? 0);
      renderCounts();
      renderList();
      return;
    }
    if (event === "notification_deleted") {
      const id = String(data.notification_id || "");
      state.items = state.items.filter((i) => i.id !== id);
      if (typeof data.unread_count === "number") state.unreadCount = data.unread_count;
      renderCounts();
      renderList();
      return;
    }
  }

  function mergeNotification(raw, { live = false } = {}) {
    if (!raw || !raw.id) return;
    const id = String(raw.id);
    const index = state.items.findIndex((i) => i.id === id);
    if (index >= 0) {
      const existing = state.items[index];
      const wasRead = Boolean(existing.is_read);
      Object.assign(existing, raw);
      if (wasRead !== Boolean(existing.is_read)) {
        if (existing.is_read) state.unreadCount = Math.max(0, state.unreadCount - 1);
        else state.unreadCount += 1;
      }
      if (!matchesFilter(existing)) {
        state.items.splice(index, 1);
      }
      renderCounts();
      renderList();
      return;
    }
    const item = { ...raw, is_read: Boolean(raw.is_read) };
    if (state.seenIds.has(id)) {
      // Already observed (e.g. replay after reconnect); do not double count or alert.
      return;
    }
    state.seenIds.add(id);
    if (!item.is_read) state.unreadCount += 1;
    if (matchesFilter(item)) {
      state.items.unshift(item);
      state.items = state.items.slice(0, 200);
      sortItems();
    }
    renderCounts();
    renderList();
    if (live) alertUser(item);
  }

  async function resync() {
    const token = state.activeToken;
    if (!token) return;
    try {
      const listRes = await api.listNotifications(token, { filter: state.filter, limit: 100 });
      if (token !== state.activeToken) return;
      const incoming = Array.isArray(listRes.items) ? listRes.items : [];
      state.items = incoming.map((i) => ({ ...i }));
      state.items.forEach((i) => state.seenIds.add(String(i.id)));
      state.unreadCount = Number(listRes.unread_count ?? 0);
      renderCounts();
      renderList();
    } catch (err) {
      if (err.status === 401) setStatus("Sign in required", "err");
    }
  }

  async function startStream() {
    if (state.stopped || !state.activeToken) return;
    if (state.connecting) return;
    const token = state.activeToken;
    const generation = state.streamGeneration;
    state.connecting = true;
    const ctrl = new AbortController();
    state.abortCtrl = ctrl;
    setStatus("Connecting...");
    try {
      const resp = await fetch(apiUrl("/api/v1/notifications/events"), {
        method: "GET",
        headers: {
          Authorization: `Bearer ${token}`,
          Accept: "text/event-stream",
          ...(location.hostname.includes("ngrok") || getApiBase().includes("ngrok")
            ? { "ngrok-skip-browser-warning": "true" }
            : {}),
        },
        signal: ctrl.signal,
        cache: "no-store",
      });
      if (generation !== state.streamGeneration) return;
      if (resp.status === 401) {
        state.connecting = false;
        setStatus("Sign in required", "err");
        return;
      }
      if (!resp.ok || !resp.body) {
        throw new Error(`SSE HTTP ${resp.status}`);
      }
      state.connecting = false;
      state.reconnectDelay = 1000;
      // Catch up on anything missed while offline before reading live frames.
      await resync();
      if (generation !== state.streamGeneration) return;
      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        if (generation !== state.streamGeneration) return;
        buffer += decoder.decode(value, { stream: true });
        const parts = buffer.split(/\r?\n\r?\n/);
        buffer = parts.pop() || "";
        for (const part of parts) {
          const parsed = parseSseBlock(part);
          if (parsed) handleStreamEvent(parsed.event, parsed.data);
        }
      }
      // Stream ended unexpectedly; reconnect.
      if (generation === state.streamGeneration) {
        scheduleReconnect(generation);
      }
    } catch (err) {
      if (state.stopped || generation !== state.streamGeneration) return;
      if (err?.name === "AbortError") return;
      state.connecting = false;
      scheduleReconnect(generation);
    } finally {
      if (generation === state.streamGeneration) {
        state.connecting = false;
        if (state.abortCtrl === ctrl) state.abortCtrl = null;
      }
    }
  }

  // --------------------------------------------------------------- devices

  async function registerDevice(token) {
    if (!token || state.deviceRegisteredFor === token) return;
    state.deviceRegisteredFor = token;
    try {
      await api.registerNotificationDevice(token, {
        device_key: state.deviceKey,
        device_name: `Web Browser (${navigator.platform || "web"})`.slice(0, 120),
        platform: "web",
        push_provider: Notification.permission === "granted" ? "browser" : "",
      });
    } catch {
      state.deviceRegisteredFor = "";
    }
  }

  // ----------------------------------------------------------- token/load

  async function loadInitial() {
    const token = state.activeToken;
    if (!token) {
      renderAll();
      return;
    }
    try {
      const [listRes, prefsRes] = await Promise.all([
        api.listNotifications(token, { filter: state.filter, limit: 100 }),
        api.getNotificationPreferences(token),
      ]);
      if (token !== state.activeToken) return;
      state.items = (listRes.items || []).map((i) => ({ ...i }));
      state.items.forEach((i) => state.seenIds.add(String(i.id)));
      state.unreadCount = Number(listRes.unread_count ?? 0);
      state.prefs = { ...DEFAULT_PREFS, ...prefsRes };
      state.prefsLoaded = true;
      setStatus("Loading...");
      renderAll();
      registerDevice(token);
    } catch (err) {
      if (token !== state.activeToken) return;
      if (err.status === 401) {
        setStatus("Sign in required", "err");
      } else {
        setStatus("Offline - will retry", "warn");
      }
      renderAll();
    }
  }

  function setToken(nextToken) {
    const normalized = String(nextToken || "").trim();
    if (normalized === state.token && !state.stopped) return;
    stopStream();
    state.token = normalized;
    state.activeToken = normalized;
    state.stopped = !normalized;
    state.items = [];
    state.unreadCount = 0;
    state.seenIds = new Set();
    state.notifiedIds = new Set();
    state.prefs = { ...DEFAULT_PREFS };
    state.prefsLoaded = false;
    state.resolvingApprovals = new Set();
    state.deviceRegisteredFor = "";
    state.reconnectDelay = 1000;
    setStatus(normalized ? "Connecting..." : "No token");
    renderAll();
    if (!normalized) return;
    loadInitial();
    startStream();
  }

  async function setFilter(nextFilter) {
    if (!["all", "unread", "chat", "approvals"].includes(nextFilter)) return;
    if (nextFilter === state.filter) return;
    state.filter = nextFilter;
    renderFilters();
    const token = state.activeToken;
    if (!token) {
      renderList();
      return;
    }
    try {
      const res = await api.listNotifications(token, { filter: state.filter, limit: 100 });
      if (token !== state.activeToken) return;
      state.items = (res.items || []).map((i) => ({ ...i }));
      state.items.forEach((i) => state.seenIds.add(String(i.id)));
      state.unreadCount = Number(res.unread_count ?? state.unreadCount);
      renderCounts();
      renderList();
    } catch (err) {
      toast(`Notification filter failed: ${err.message}`, "err");
      renderList();
    }
  }

  // --------------------------------------------------------- panel control

  function openPanel() {
    state.panelOpen = true;
    ui.popover?.classList.remove("hidden");
    ui.btn?.setAttribute("aria-expanded", "true");
    const rect = ui.btn?.getBoundingClientRect();
    if (ui.popover && rect) {
      const width = Math.min(420, window.innerWidth - 16);
      ui.popover.style.width = `${width}px`;
      const left = Math.max(8, Math.min(rect.right - width, window.innerWidth - width - 8));
      ui.popover.style.left = `${left}px`;
      ui.popover.style.top = `${Math.min(rect.bottom + 6, Math.max(8, window.innerHeight - 260))}px`;
    }
    renderList();
    renderCounts();
    renderEnableButton();
  }

  function closePanel() {
    state.panelOpen = false;
    ui.popover?.classList.add("hidden");
    ui.btn?.setAttribute("aria-expanded", "false");
  }

  function togglePanel() {
    if (state.panelOpen) closePanel();
    else openPanel();
  }

  // ---------------------------------------------------------------- events

  function bind() {
    ui.btn?.addEventListener("click", (e) => {
      e.stopPropagation();
      togglePanel();
    });
    ui.popover?.addEventListener("click", (e) => e.stopPropagation());
    document.addEventListener("click", (e) => {
      if (!state.panelOpen) return;
      if (e.target.closest("#notif-popover") || e.target.closest("#notif-btn")) return;
      closePanel();
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && state.panelOpen) closePanel();
    });

    ui.filters.forEach((btn) => {
      btn.addEventListener("click", () => setFilter(btn.dataset.nfilter));
    });
    ui.markAllBtn?.addEventListener("click", markAllRead);
    ui.clearAllBtn?.addEventListener("click", clearAll);
    ui.prefsBtn?.addEventListener("click", () => {
      closePanel();
      onOpenSettings?.("notifications");
    });
    ui.enableBrowserBtn?.addEventListener("click", enableBrowserAlerts);

    ui.list?.addEventListener("click", (e) => {
      const actionBtn = e.target.closest("[data-nact]");
      if (actionBtn) {
        e.stopPropagation();
        const item = state.items.find((i) => i.id === actionBtn.dataset.nid);
        if (!item) return;
        const act = actionBtn.dataset.nact;
        if (act === "approve") decideFromNotification(item, "approve");
        else if (act === "reject") decideFromNotification(item, "reject");
        else if (act === "read") markRead(item);
        else if (act === "delete") deleteOne(item);
        return;
      }
      const row = e.target.closest(".notif-item");
      if (!row) return;
      const item = state.items.find((i) => i.id === row.dataset.nid);
      if (item) openNavigation(item);
    });
    ui.list?.addEventListener("keydown", (e) => {
      if (e.key !== "Enter" && e.key !== " ") return;
      const row = e.target.closest(".notif-item");
      if (!row) return;
      e.preventDefault();
      const item = state.items.find((i) => i.id === row.dataset.nid);
      if (item) openNavigation(item);
    });

    document.addEventListener("visibilitychange", () => {
      if (document.hidden || !state.activeToken) return;
      resync();
      if (!state.connecting && !state.abortCtrl && !state.reconnectTimer) {
        startStream();
      }
    });
  }

  bind();
  renderAll();

  return {
    setToken,
    refresh: resync,
    openPanel,
    closePanel,
    togglePanel,
    playChime,
    getState: () => ({
      filter: state.filter,
      unreadCount: state.unreadCount,
      items: state.items.map((i) => ({ ...i })),
      prefs: { ...state.prefs },
    }),
  };
}
