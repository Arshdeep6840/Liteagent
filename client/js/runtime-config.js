// Default same-origin config for local FastAPI serving.
// On Vercel, set LITEAGENT_API_BASE_URL in Project Settings -> Environment Variables
// so the build command writes your production Hub URL into this file.
window.__LITEAGENT_CONFIG__ = window.__LITEAGENT_CONFIG__ || {
  apiBaseUrl: "",
};
