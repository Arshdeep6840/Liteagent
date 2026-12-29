// Global Developer Profile / My Identity widget with live SSE sync.
import { api } from "./api.js";
import { apiUrl } from "./config.js";
import { icon } from "./icons.js";
import { escapeHtml } from "./markdown.js";

function platformIconName(platform) {
  const p = String(platform || "").toLowerCase();
  if (p === "linkedin") return "linkedin";
  if (p === "github") return "github";
  if (p === "instagram") return "instagram";
  if (p === "twitter" || p === "x") return "twitter";
  if (p === "youtube") return "youtube";
  if (p === "portfolio" || p === "website") return "globe";
  return "link";
}

function initialsFor(name) {
  const cleaned = String(name || "").trim();
  if (!cleaned) return "";
  return cleaned
    .split(/\s+/)
    .slice(0, 2)
    .map((part) => part[0] || "")
    .join("")
    .toUpperCase();
}

function safeExternal(url) {
  const s = String(url || "").trim();
  return /^https?:\/\//i.test(s) ? s : "";
}

export function createDeveloperProfileWidget({ buttonEl, modalEl, bodyEl, closeBtn }) {
  let profile = null;
  let sseCtrl = null;
  let reconnectTimer = null;
  let attempt = 0;

  function isVisibleProfile(p) {
    return Boolean(p && p.is_visible && p.has_profile);
  }

  function renderSidebarTrigger() {
    if (!buttonEl) return;
    if (!isVisibleProfile(profile)) {
      buttonEl.classList.add("hidden");
      if (modalEl && !modalEl.classList.contains("hidden")) {
        modalEl.classList.add("hidden");
      }
      return;
    }
    const avatarUrl = profile.avatar_url ? apiUrl(String(profile.avatar_url)) : "";
    const label = profile.display_name || "My Profile";
    const sub = profile.professional_title || "";
    const initials = initialsFor(label);

    const avatarHtml = avatarUrl
      ? `<span class="dev-mini-avatar"><img src="${escapeHtml(avatarUrl)}" alt="" /></span>`
      : initials
        ? `<span class="dev-mini-avatar dev-mini-initials">${escapeHtml(initials)}</span>`
        : icon("user", "icon-sm");

    buttonEl.innerHTML =
      `${avatarHtml}` +
      `<span class="dev-trigger-text">` +
      `<span class="dev-trigger-name">${escapeHtml(label)}</span>` +
      (sub ? `<span class="dev-trigger-sub">${escapeHtml(sub)}</span>` : "") +
      `</span>`;
    buttonEl.classList.remove("hidden");
  }

  function renderModalBody() {
    if (!bodyEl) return;
    if (!isVisibleProfile(profile)) {
      bodyEl.innerHTML = "";
      return;
    }
    const p = profile;
    const initials = initialsFor(p.display_name || "Developer");
    const resolvedAvatar = p.avatar_url ? apiUrl(String(p.avatar_url)) : "";
    const avatarHtml = resolvedAvatar
      ? `<img src="${escapeHtml(resolvedAvatar)}" alt="${escapeHtml(p.display_name || "Developer")}" />`
      : `<span>${escapeHtml(initials || "D")}</span>`;

    const contacts = [];
    if (p.email) {
      contacts.push(
        `<a class="dev-contact-row" href="mailto:${escapeHtml(p.email)}">` +
          `${icon("mail", "icon-sm")}<span>${escapeHtml(p.email)}</span></a>`
      );
    }
    if (p.phone && p.phone_href) {
      contacts.push(
        `<a class="dev-contact-row" href="${escapeHtml(p.phone_href)}">` +
          `${icon("phone", "icon-sm")}<span>${escapeHtml(p.phone)}</span></a>`
      );
    }

    const links = Array.isArray(p.social_links)
      ? p.social_links.filter((l) => safeExternal(l?.url))
      : [];

    const hasHeaderMeta = Boolean(p.display_name || p.professional_title || p.location || p.avatar_url);
    bodyEl.innerHTML = `
      <div class="dev-card">
        ${
          hasHeaderMeta
            ? `<div class="dev-card-head">
                <div class="dev-avatar-lg">${avatarHtml}</div>
                <div class="dev-head-meta">
                  ${p.display_name ? `<div class="dev-name">${escapeHtml(p.display_name)}</div>` : ""}
                  ${p.professional_title ? `<div class="dev-role">${escapeHtml(p.professional_title)}</div>` : ""}
                  ${p.location ? `<div class="dev-loc">${icon("mapPin", "icon-sm")}<span>${escapeHtml(p.location)}</span></div>` : ""}
                </div>
              </div>`
            : ""
        }
        ${p.bio ? `<p class="dev-bio">${escapeHtml(p.bio)}</p>` : ""}
        ${contacts.length ? `<div class="dev-contacts">${contacts.join("")}</div>` : ""}
        ${
          links.length
            ? `<div class="dev-links">
                ${links
                  .map(
                    (l) =>
                      `<a class="dev-link-pill" href="${escapeHtml(safeExternal(l.url))}" target="_blank" rel="noopener noreferrer">` +
                      `${icon(platformIconName(l.platform), "icon-sm")}` +
                      `<span>${escapeHtml(l.label || l.platform)}</span>` +
                      `${icon("external", "icon-xs")}` +
                      `</a>`
                  )
                  .join("")}
              </div>`
            : ""
        }
      </div>`;
  }

  function applyProfile(next) {
    profile = next || null;
    renderSidebarTrigger();
    if (modalEl && !modalEl.classList.contains("hidden")) {
      renderModalBody();
    }
  }

  async function refresh() {
    try {
      const data = await api.getProfile();
      applyProfile(data);
    } catch {
      // Keep last cached profile when offline.
    }
  }

  function open() {
    if (!isVisibleProfile(profile) || !modalEl) return;
    renderModalBody();
    modalEl.classList.remove("hidden");
  }

  function close() {
    modalEl?.classList.add("hidden");
  }

  function stopStream() {
    if (reconnectTimer) {
      clearTimeout(reconnectTimer);
      reconnectTimer = null;
    }
    if (sseCtrl) {
      try {
        sseCtrl.abort();
      } catch {
        // ignore
      }
      sseCtrl = null;
    }
  }

  async function startStream() {
    stopStream();
    sseCtrl = new AbortController();
    try {
      const resp = await fetch(apiUrl("/api/v1/profile/events"), {
        headers: api.headers(),
        signal: sseCtrl.signal,
      });
      if (!resp.ok || !resp.body) throw new Error(`HTTP ${resp.status}`);
      attempt = 0;
      const reader = resp.body.getReader();
      const dec = new TextDecoder();
      let buf = "";
      let evName = "message";
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        const lines = buf.split("\n");
        buf = lines.pop() || "";
        for (const raw of lines) {
          const line = raw.trimEnd();
          if (!line) {
            evName = "message";
            continue;
          }
          if (line.startsWith("event:")) {
            evName = line.slice(6).trim();
          } else if (line.startsWith("data:") && evName === "profile_changed") {
            try {
              applyProfile(JSON.parse(line.slice(5).trim()));
            } catch {
              refresh();
            }
          }
        }
      }
      throw new Error("Profile SSE closed");
    } catch (err) {
      if (err.name === "AbortError") return;
      attempt++;
      const delay =
        Math.min(30000, 1500 * Math.pow(2, Math.min(attempt - 1, 4))) +
        Math.floor(Math.random() * 500);
      reconnectTimer = setTimeout(startStream, delay);
    }
  }

  buttonEl?.addEventListener("click", open);
  closeBtn?.addEventListener("click", close);
  modalEl?.addEventListener("click", (e) => {
    if (e.target === modalEl) close();
  });
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) refresh();
  });
  window.addEventListener("beforeunload", stopStream);
  window.addEventListener("pagehide", stopStream);

  refresh().then(() => startStream());
  return { refresh, open, close, stop: stopStream };
}
