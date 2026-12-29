// Runtime API base configuration for decoupled Vercel frontend + Docker backend.
// Resolution order:
//   1. window.__LITEAGENT_CONFIG__.apiBaseUrl (set by /js/runtime-config.js at build/deploy time)
//   2. <meta name="liteagent-api-base" content="https://api.example.com">
//   3. localStorage.getItem("liteagent_api_base")
//   4. "" (same-origin fallback when served directly by FastAPI)

const STORAGE_KEY = "liteagent_api_base";

function normalizeBase(raw) {
  return String(raw || "").trim().replace(/\/+$/, "");
}

export function getApiBase() {
  if (typeof window !== "undefined") {
    const winCfg = window.__LITEAGENT_CONFIG__ && window.__LITEAGENT_CONFIG__.apiBaseUrl;
    if (winCfg) return normalizeBase(winCfg);
  }
  if (typeof document !== "undefined") {
    const meta = document.querySelector('meta[name="liteagent-api-base"]');
    if (meta && meta.content) return normalizeBase(meta.content);
  }
  if (typeof localStorage !== "undefined") {
    try {
      const saved = localStorage.getItem(STORAGE_KEY);
      if (saved) return normalizeBase(saved);
    } catch {}
  }
  return "";
}

export function setApiBase(url) {
  const clean = normalizeBase(url);
  if (typeof localStorage !== "undefined") {
    try {
      if (clean) localStorage.setItem(STORAGE_KEY, clean);
      else localStorage.removeItem(STORAGE_KEY);
    } catch {}
  }
  return clean;
}

export function apiUrl(path) {
  if (/^https?:\/\//i.test(path)) return path;
  const base = getApiBase();
  const rel = path.startsWith("/") ? path : `/${path}`;
  return base ? `${base}${rel}` : rel;
}

export function wsUrl(path) {
  const base = getApiBase();
  const rel = path.startsWith("/") ? path : `/${path}`;
  if (base) {
    const wsBase = base.replace(/^http:\/\//i, "ws://").replace(/^https:\/\//i, "wss://");
    return `${wsBase}${rel}`;
  }
  const proto = typeof location !== "undefined" && location.protocol === "https:" ? "wss:" : "ws:";
  const host = typeof location !== "undefined" ? location.host : "127.0.0.1:8000";
  return `${proto}//${host}${rel}`;
}
