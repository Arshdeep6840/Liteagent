// Centralized LiteAgent Hub API client with decoupled API base, ngrok header & clean errors.
import { apiUrl, getApiBase } from "./config.js";

function baseHeaders(token = "", extra = {}) {
  const h = { ...extra };
  if (token) h.Authorization = `Bearer ${token}`;
  const host = typeof location !== "undefined" ? location.hostname : "";
  const base = getApiBase();
  if (host.includes("ngrok") || base.includes("ngrok")) {
    h["ngrok-skip-browser-warning"] = "true";
  }
  return h;
}

async function parseError(resp) {
  let detail = `HTTP ${resp.status}`;
  try {
    const data = await resp.json();
    if (data && data.detail) {
      detail = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
    }
  } catch {
    // non-JSON response
  }
  const err = new Error(detail);
  err.status = resp.status;
  return err;
}

async function request(path, { method = "GET", token = "", body = undefined, signal = undefined } = {}) {
  const headers = baseHeaders(token, body !== undefined ? { "Content-Type": "application/json" } : {});
  const resp = await fetch(apiUrl(path), {
    method,
    headers,
    signal,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  if (!resp.ok) throw await parseError(resp);
  if (resp.status === 204) return null;
  const ct = resp.headers.get("content-type") || "";
  return ct.includes("application/json") ? resp.json() : resp.text();
}

export const api = {
  headers: baseHeaders,

  health: () => request("/api/v1/health"),

  getProfile: () => request("/api/v1/profile"),

  generateToken: (label = "web-user") =>
    request("/api/v1/tokens/generate", { method: "POST", body: { label } }),

  tokenIdentity: (token) => request("/api/v1/tokens/me", { token }),

  listModels: (token) => request("/api/v1/models", { token }),

  listTools: (token) => request("/api/v1/tools", { token }),

  toggleServer: (token, serverName, enabled) =>
    request("/api/v1/tools", {
      method: "PATCH",
      token,
      body: { server_name: serverName, enabled },
    }),

  toggleTool: (token, toolName, enabled) =>
    request("/api/v1/tools", {
      method: "PATCH",
      token,
      body: { name: toolName, enabled },
    }),

  listSessions: (token, limit = 100) =>
    request(`/api/v1/sessions?limit=${limit}`, { token }),

  createSession: (token, { title = "New Chat", active_model = null } = {}) =>
    request("/api/v1/sessions", {
      method: "POST",
      token,
      body: { title, ...(active_model ? { active_model } : {}) },
    }),

  getSessionMessages: (token, sessionId, limit = 200) =>
    request(`/api/v1/sessions/${encodeURIComponent(sessionId)}/messages?limit=${limit}`, { token }),

  updateSession: (token, sessionId, payload) =>
    request(`/api/v1/sessions/${encodeURIComponent(sessionId)}`, {
      method: "PATCH",
      token,
      body: payload,
    }),

  deleteSession: (token, sessionId) =>
    request(`/api/v1/sessions/${encodeURIComponent(sessionId)}`, {
      method: "DELETE",
      token,
    }),

  decideApproval: (token, approvalId, decision, rememberMode = null, nonce = null) =>
    request(`/api/v1/approvals/${encodeURIComponent(approvalId)}`, {
      method: "POST",
      token,
      body: {
        decision,
        ...(rememberMode ? { remember_mode: rememberMode } : {}),
        ...(nonce ? { nonce } : {}),
      },
    }),

  // ==================== NOTIFICATIONS ====================
  listNotifications: (token, { filter = "all", limit = 50, offset = 0 } = {}) => {
    const q = new URLSearchParams({ limit: String(limit), offset: String(offset) });
    if (filter && filter !== "all") q.set("filter", filter);
    return request(`/api/v1/notifications?${q.toString()}`, { token });
  },

  unreadNotificationCount: (token) =>
    request("/api/v1/notifications/unread-count", { token }),

  markNotificationRead: (token, notificationId, isRead = true) =>
    request(`/api/v1/notifications/${encodeURIComponent(notificationId)}/read`, {
      method: "POST",
      token,
      body: { is_read: isRead },
    }),

  markAllNotificationsRead: (token) =>
    request("/api/v1/notifications/read-all", { method: "POST", token }),

  deleteNotification: (token, notificationId) =>
    request(`/api/v1/notifications/${encodeURIComponent(notificationId)}`, {
      method: "DELETE",
      token,
    }),

  clearNotifications: (token, { onlyRead = false } = {}) =>
    request(`/api/v1/notifications${onlyRead ? "?only_read=true" : ""}`, {
      method: "DELETE",
      token,
    }),

  getNotificationPreferences: (token) =>
    request("/api/v1/notifications/preferences", { token }),

  updateNotificationPreferences: (token, updates) =>
    request("/api/v1/notifications/preferences", {
      method: "PATCH",
      token,
      body: updates,
    }),

  retryNotificationDeliveries: (token) =>
    request("/api/v1/notifications/deliveries/retry", { method: "POST", token }),

  registerNotificationDevice: (token, payload) =>
    request("/api/v1/notifications/devices", {
      method: "POST",
      token,
      body: payload,
    }),

  listNotificationDevices: (token) => request("/api/v1/notifications/devices", { token }),

  deleteNotificationDevice: (token, deviceId) =>
    request(`/api/v1/notifications/devices/${encodeURIComponent(deviceId)}`, {
      method: "DELETE",
      token,
    }),

  listPermissions: (token) => request("/api/v1/permissions", { token }),

  setToolPermission: (token, toolName, mode) =>
    request(`/api/v1/permissions/tools/${encodeURIComponent(toolName)}`, {
      method: "PUT",
      token,
      body: { mode },
    }),

  setCategoryPermission: (token, category, mode) =>
    request(`/api/v1/permissions/categories/${encodeURIComponent(category)}`, {
      method: "PUT",
      token,
      body: { mode },
    }),

  bulkPermissions: (token, action) =>
    request("/api/v1/permissions/bulk", {
      method: "POST",
      token,
      body: { action },
    }),

  setDisableAllTools: (token, disabled) =>
    request("/api/v1/permissions/disable-all", {
      method: "PUT",
      token,
      body: { disabled },
    }),

  permissionAudit: (token, limit = 30) =>
    request(`/api/v1/permissions/audit?limit=${limit}`, { token }),

  activeOperations: (token) => request("/api/v1/permissions/active", { token }),

  exportPermissions: (token) =>
    request("/api/v1/permissions/export", { method: "POST", token }),

  importPermissions: (token, bundle) =>
    request("/api/v1/permissions/import", {
      method: "POST",
      token,
      body: bundle,
    }),

  cancelTask: (token, taskRunId) =>
    request(`/api/v1/tasks/${encodeURIComponent(taskRunId)}/cancel`, {
      method: "POST",
      token,
    }),

  controlStatus: (token) => request("/api/v1/control/status", { token }),

  listDevices: (token) => request("/api/v1/devices", { token }),

  listAudit: (token, limit = 25) => request(`/api/v1/audit?limit=${limit}`, { token }),

  emergencyStop: (token) =>
    request("/api/v1/tasks/emergency-stop", { method: "POST", token }),

  resetEmergencyStop: (token) =>
    request("/api/v1/tasks/emergency-stop/reset", { method: "POST", token }),

  metrics: (token) => request("/api/v1/metrics", { token }),

  voiceStatus: (token) => request("/api/v1/voice/status", { token }),

  getVoiceSettings: (token) => request("/api/v1/voice/settings", { token }),

  saveVoiceSettings: (token, payload) =>
    request("/api/v1/voice/settings", { method: "PUT", token, body: payload }),

  prepareVoiceCommand: (token, text, wakePhrase = "Hey Lite") =>
    request("/api/v1/voice/command", {
      method: "POST",
      token,
      body: { text, wake_phrase: wakePhrase },
    }),

  async transcribeAudio(token, blob, filename = "command.webm") {
    const fd = new FormData();
    fd.append("file", blob, filename);
    const resp = await fetch(apiUrl("/api/v1/voice/transcribe"), {
      method: "POST",
      headers: baseHeaders(token),
      body: fd,
    });
    if (!resp.ok) throw await parseError(resp);
    return resp.json();
  },

  async speakText(token, text) {
    const resp = await fetch(apiUrl("/api/v1/voice/speak"), {
      method: "POST",
      headers: baseHeaders(token, { "Content-Type": "application/json" }),
      body: JSON.stringify({ text }),
    });
    if (!resp.ok) throw await parseError(resp);
    return resp.blob();
  },

  async streamChat(token, payload, { signal, onEvent }) {
    const resp = await fetch(apiUrl("/api/v1/chat/stream"), {
      method: "POST",
      headers: baseHeaders(token, { "Content-Type": "application/json" }),
      signal,
      body: JSON.stringify(payload),
    });
    if (!resp.ok) throw await parseError(resp);
    if (!resp.body) throw new Error("Streaming response body unavailable.");

    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let currentEvent = "message";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop() || "";

      for (const raw of lines) {
        const line = raw.trimEnd();
        if (!line) {
          currentEvent = "message";
          continue;
        }
        if (line.startsWith("event:")) {
          currentEvent = line.slice(6).trim();
        } else if (line.startsWith("data:")) {
          const rawData = line.slice(5).trim();
          if (!rawData) continue;
          try {
            onEvent(currentEvent, JSON.parse(rawData));
          } catch {
            // ignore malformed frame
          }
        }
      }
    }
  },
};
