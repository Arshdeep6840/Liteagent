// Settings -> Permissions & Approvals UI Controller (optimistic per-row updates, zero reloads).
import { api } from "./api.js";
import { icon } from "./icons.js";
import { escapeHtml } from "./markdown.js";

function formatLastUsed(iso) {
  if (!iso) return "Never";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "Never";
  return d.toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

function modeShortClass(mode) {
  if (mode === "always_allow") return "active allow";
  if (mode === "ask_me") return "active ask";
  if (mode === "always_reject") return "active reject";
  return "";
}

export function createPermissionsPanel({ root, getToken, toast, onEmergencyChanged }) {
  let data = null;
  let search = "";
  let catFilter = "all";
  let modeFilter = "all";
  let auditOpen = false;
  let auditItems = [];
  const pendingTools = new Set();
  const pendingCats = new Set();

  function getScrollContainer() {
    return root.closest(".modal-body") || root;
  }

  function applySegVisual(segEl, mode, saving = false) {
    if (!segEl) return;
    segEl.classList.toggle("saving", saving);
    segEl.querySelectorAll("button").forEach((b) => {
      const m = b.dataset.mode;
      b.className = m === mode ? modeShortClass(m) : "";
      b.disabled = saving;
    });
  }

  function updateToolRowDom(toolName, toolObj, saving = false) {
    const row = root.querySelector(`.perm-tool-row[data-tool-row="${CSS.escape(toolName)}"]`);
    if (!row) return;
    applySegVisual(row.querySelector(".perm-mode-seg"), toolObj.effective_mode, saving);
    const srcEl = row.querySelector("[data-source-label]");
    if (srcEl) srcEl.textContent = `Source: ${toolObj.source.replace(/_/g, " ")}`;
    const badgeHost = row.querySelector("[data-override-slot]");
    if (badgeHost) {
      badgeHost.innerHTML = toolObj.source === "tool_override"
        ? `<span class="perm-override-pill">Custom</span>`
        : "";
    }
  }

  function notifyPermissionSync(detail) {
    try {
      window.dispatchEvent(new CustomEvent("liteagent:permission-changed", { detail }));
      localStorage.setItem(
        "liteagent_perm_sync_ping",
        JSON.stringify({ ...detail, ts: Date.now() })
      );
    } catch {
      // ignore storage quota errors
    }
  }

  async function load({ silent = false } = {}) {
    const token = getToken();
    if (!token) {
      root.innerHTML = `<div class="panel-section"><span style="font-size:0.84rem;color:var(--text-muted);">Generate or paste a personal token in the General tab to manage per-tool permissions privately.</span></div>`;
      return;
    }
    const scroller = getScrollContainer();
    const prevScroll = scroller.scrollTop;
    if (!silent && !data) {
      root.innerHTML = `<div style="padding:12px;font-size:0.84rem;color:var(--text-muted);">Loading permissions…</div>`;
    }
    try {
      const [perms, audit] = await Promise.all([
        api.listPermissions(token),
        auditOpen ? api.permissionAudit(token, 25) : Promise.resolve(null),
      ]);
      data = perms;
      if (audit) auditItems = audit.items || [];
      render();
      scroller.scrollTop = prevScroll;
    } catch (err) {
      if (!data) {
        root.innerHTML = `<div class="error-inline">${icon("alertCircle", "icon-sm")}<span>${escapeHtml(err.message)}</span></div>`;
      } else {
        toast(`Sync failed: ${err.message}`, "err");
      }
    }
  }

  function filteredTools() {
    const tools = data?.tools || [];
    const q = search.trim().toLowerCase();
    return tools.filter((t) => {
      if (catFilter !== "all" && t.category !== catFilter) return false;
      if (modeFilter !== "all" && t.effective_mode !== modeFilter) return false;
      if (q) {
        const hay = `${t.name} ${t.description} ${t.server_name} ${t.category}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }

  function segHtml(current, attrName, attrVal, saving = false) {
    const dis = saving ? "disabled" : "";
    return `
      <div class="perm-mode-seg${saving ? " saving" : ""}" role="group" aria-label="Permission mode">
        <button type="button" class="${current === "always_allow" ? "active allow" : ""}" data-${attrName}="${escapeHtml(attrVal)}" data-mode="always_allow" ${dis}>Allow</button>
        <button type="button" class="${current === "ask_me" ? "active ask" : ""}" data-${attrName}="${escapeHtml(attrVal)}" data-mode="ask_me" ${dis}>Ask</button>
        <button type="button" class="${current === "always_reject" ? "active reject" : ""}" data-${attrName}="${escapeHtml(attrVal)}" data-mode="always_reject" ${dis}>Reject</button>
      </div>`;
  }

  function render() {
    if (!data) return;
    const scroller = getScrollContainer();
    const prevScroll = scroller.scrollTop;
    const tools = filteredTools();
    const byCat = new Map();
    for (const c of data.categories || []) byCat.set(c, []);
    for (const t of tools) {
      if (!byCat.has(t.category)) byCat.set(t.category, []);
      byCat.get(t.category).push(t);
    }

    const catOptions = [`<option value="all">All categories</option>`]
      .concat(
        (data.categories || []).map(
          (c) => `<option value="${escapeHtml(c)}" ${catFilter === c ? "selected" : ""}>${escapeHtml(c)}</option>`
        )
      )
      .join("");

    const cardsHtml = [...byCat.entries()]
      .filter(([, list]) => list.length > 0)
      .map(([cat, list]) => {
        const catDefault = data.category_defaults?.[cat] || "";
        const rowsHtml = list
          .map(
            (t) => `
            <div class="perm-tool-row" data-tool-row="${escapeHtml(t.name)}">
              <div class="perm-tool-info">
                <div class="perm-tool-top">
                  <span class="tier-badge tier-${t.risk_tier}">T${t.risk_tier}</span>
                  <span class="perm-tool-name">${escapeHtml(t.name)}</span>
                  <span data-override-slot>${t.source === "tool_override" ? `<span class="perm-override-pill">Custom</span>` : ""}</span>
                  ${t.sensitive_safeguard ? `<span class="perm-safeguard-pill" title="${escapeHtml(t.sensitive_reason)}">Safeguard</span>` : ""}
                  ${!t.enabled ? `<span class="audit-status rejected">Disabled</span>` : ""}
                </div>
                <div class="perm-tool-desc">${escapeHtml(t.description || "No description.")}</div>
                <div class="perm-tool-sub">
                  <span>Server: <code>${escapeHtml(t.server_name)}</code></span>
                  <span>Last run: ${escapeHtml(formatLastUsed(t.last_executed_at))}</span>
                  <span data-source-label>Source: ${escapeHtml(t.source.replace(/_/g, " "))}</span>
                </div>
              </div>
              ${segHtml(t.effective_mode, "tool", t.name, pendingTools.has(t.name))}
            </div>`
          )
          .join("");

        return `
          <div class="perm-cat-card" data-cat-card="${escapeHtml(cat)}">
            <div class="perm-cat-head">
              <div class="perm-cat-title">
                <span>${escapeHtml(cat)}</span>
                <span class="perm-cat-meta">${list.length} tool${list.length === 1 ? "" : "s"} · Default won't overwrite custom</span>
              </div>
              ${segHtml(catDefault, "cat", cat, pendingCats.has(cat))}
            </div>
            <div>${rowsHtml}</div>
          </div>`;
      })
      .join("");

    const auditHtml = auditOpen
      ? `<div class="panel-section" style="margin-top:8px;">
           <div class="panel-section-title"><span>Permission Change Audit Log</span><span>${auditItems.length}</span></div>
           ${auditItems.length
             ? auditItems
                 .map(
                   (a) => `
                   <div class="audit-row">
                     <span class="audit-row-name">${escapeHtml(a.action)}: ${escapeHtml(a.target)}</span>
                     <span class="audit-status">${escapeHtml(a.new_mode || "default")}</span>
                     <span class="mono" style="font-size:0.66rem;color:var(--text-faint);">${escapeHtml(formatLastUsed(a.created_at))}</span>
                   </div>`
                 )
                 .join("")
             : `<span style="font-size:0.78rem;color:var(--text-faint);">No permission changes logged yet.</span>`}
         </div>`
      : "";

    root.innerHTML = `
      <div class="perm-toolbar">
        <div class="perm-emergency-bar ${data.tools_disabled ? "disabled-all" : ""}">
          <div style="font-size:0.8rem;">
            <strong>${data.tools_disabled ? "All tool execution disabled" : "Tool execution active"}</strong>
            <div style="font-size:0.71rem;color:var(--text-muted);">
              ${data.emergency_stopped ? "Global Emergency Stop is engaged. " : ""}
              ${data.active_pending_count || 0} pending approval(s) · Always Reject overrides everything.
            </div>
          </div>
          <div style="display:flex;gap:6px;flex-wrap:wrap;">
            <button type="button" id="perm-toggle-disable" class="btn btn-sm ${data.tools_disabled ? "btn-primary" : "btn-danger"}">
              ${data.tools_disabled ? "Re-enable Tools" : "Disable All Tools"}
            </button>
            <button type="button" id="perm-revoke-all" class="btn btn-sm btn-secondary">Revoke All</button>
          </div>
        </div>

        <div class="perm-bulk-row">
          <button type="button" class="btn btn-sm btn-secondary" data-bulk="allow_all">Allow All (Safe)</button>
          <button type="button" class="btn btn-sm btn-secondary" data-bulk="ask_all">Ask for All</button>
          <button type="button" class="btn btn-sm btn-secondary" data-bulk="reject_all">Reject All</button>
          <button type="button" class="btn btn-sm btn-ghost" data-bulk="reset_defaults">Reset Defaults</button>
          <span style="margin-left:auto;display:flex;gap:4px;">
            <button type="button" id="perm-export-btn" class="btn btn-sm btn-ghost">Export</button>
            <button type="button" id="perm-import-btn" class="btn btn-sm btn-ghost">Import</button>
            <button type="button" id="perm-audit-btn" class="btn btn-sm btn-ghost">${auditOpen ? "Hide Audit" : "Audit Log"}</button>
          </span>
        </div>

        <div class="perm-filter-row">
          <input id="perm-search" class="input" type="search" placeholder="Search tools, servers, descriptions…" value="${escapeHtml(search)}" />
          <select id="perm-cat-filter" class="perm-select">${catOptions}</select>
          <select id="perm-mode-filter" class="perm-select">
            <option value="all" ${modeFilter === "all" ? "selected" : ""}>All modes</option>
            <option value="always_allow" ${modeFilter === "always_allow" ? "selected" : ""}>Always Allow</option>
            <option value="ask_me" ${modeFilter === "ask_me" ? "selected" : ""}>Ask Me</option>
            <option value="always_reject" ${modeFilter === "always_reject" ? "selected" : ""}>Always Reject</option>
          </select>
        </div>
      </div>

      <div style="margin-top:10px;">
        ${cardsHtml || `<div class="panel-section" style="text-align:center;color:var(--text-muted);font-size:0.82rem;">No tools match your filters.</div>`}
      </div>
      ${auditHtml}`;

    bind();
    scroller.scrollTop = prevScroll;
  }

  function bind() {
    const token = getToken();
    root.querySelector("#perm-search")?.addEventListener("input", (e) => {
      search = e.target.value;
      const pos = e.target.selectionStart;
      render();
      const inp = root.querySelector("#perm-search");
      if (inp) { inp.focus(); inp.setSelectionRange(pos, pos); }
    });
    root.querySelector("#perm-cat-filter")?.addEventListener("change", (e) => {
      catFilter = e.target.value;
      render();
    });
    root.querySelector("#perm-mode-filter")?.addEventListener("change", (e) => {
      modeFilter = e.target.value;
      render();
    });

    root.querySelector("#perm-toggle-disable")?.addEventListener("click", async (e) => {
      const btn = e.currentTarget;
      const prev = data.tools_disabled;
      const next = !prev;
      btn.disabled = true;
      data.tools_disabled = next;
      try {
        await api.setDisableAllTools(token, next);
        toast(next ? "All tool execution disabled" : "Tool execution re-enabled", next ? "err" : "ok");
        notifyPermissionSync({ tools_disabled: next });
        if (onEmergencyChanged) onEmergencyChanged();
        render();
      } catch (err) {
        data.tools_disabled = prev;
        btn.disabled = false;
        toast(`Failed: ${err.message}`, "err");
      }
    });

    root.querySelector("#perm-revoke-all")?.addEventListener("click", async () => {
      if (!confirm("Revoke all saved permissions and set every tool to Ask Me?")) return;
      try {
        await api.bulkPermissions(token, "revoke_all");
        toast("All permissions revoked (set to Ask Me)", "ok");
        notifyPermissionSync({ bulk: "revoke_all" });
        await load({ silent: true });
      } catch (err) {
        toast(`Failed: ${err.message}`, "err");
      }
    });

    root.querySelectorAll("[data-bulk]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const action = btn.dataset.bulk;
        if (action === "allow_all" && !confirm("Allow all tools automatically? Sensitive destructive/credential operations will still ask for approval.")) return;
        if (action === "reject_all" && !confirm("Block ALL tools with Always Reject?")) return;
        btn.disabled = true;
        try {
          await api.bulkPermissions(token, action);
          toast(`Applied ${action.replace(/_/g, " ")}`, "ok");
          notifyPermissionSync({ bulk: action });
          await load({ silent: true });
        } catch (err) {
          btn.disabled = false;
          toast(`Failed: ${err.message}`, "err");
        }
      });
    });

    // OPTIMISTIC per-tool permission toggle — zero full reload, zero scroll jump!
    root.querySelectorAll("button[data-tool]").forEach((btn) => {
      btn.addEventListener("click", async (e) => {
        e.preventDefault();
        e.stopPropagation();
        const toolName = btn.dataset.tool;
        const nextMode = btn.dataset.mode;
        if (pendingTools.has(toolName)) return;
        const toolObj = (data?.tools || []).find((t) => t.name === toolName);
        if (!toolObj || toolObj.effective_mode === nextMode) return;

        const prevEffective = toolObj.effective_mode;
        const prevOverride = toolObj.override_mode;
        const prevSource = toolObj.source;

        pendingTools.add(toolName);
        toolObj.effective_mode = nextMode;
        toolObj.override_mode = nextMode;
        toolObj.source = "tool_override";
        updateToolRowDom(toolName, toolObj, true);

        try {
          await api.setToolPermission(token, toolName, nextMode);
          pendingTools.delete(toolName);
          updateToolRowDom(toolName, toolObj, false);
          if (auditOpen) {
            api.permissionAudit(token, 25).then((a) => { auditItems = a.items || []; render(); }).catch(() => {});
          }
          notifyPermissionSync({ toolName, mode: nextMode });
          toast(`${toolName} → ${nextMode.replace(/_/g, " ")}`, "ok");
        } catch (err) {
          pendingTools.delete(toolName);
          toolObj.effective_mode = prevEffective;
          toolObj.override_mode = prevOverride;
          toolObj.source = prevSource;
          updateToolRowDom(toolName, toolObj, false);
          toast(`Failed to save ${toolName}: ${err.message}`, "err");
        }
      });
    });

    // OPTIMISTIC category default toggle — never overwrites explicit per-tool overrides!
    root.querySelectorAll("button[data-cat]").forEach((btn) => {
      btn.addEventListener("click", async (e) => {
        e.preventDefault();
        e.stopPropagation();
        const cat = btn.dataset.cat;
        const nextMode = btn.dataset.mode;
        if (pendingCats.has(cat)) return;
        const prevDefault = data.category_defaults?.[cat] || "";
        const affectedPrev = [];

        pendingCats.add(cat);
        data.category_defaults = { ...(data.category_defaults || {}), [cat]: nextMode };
        const catCard = root.querySelector(`.perm-cat-card[data-cat-card="${CSS.escape(cat)}"]`);
        applySegVisual(catCard?.querySelector(".perm-cat-head .perm-mode-seg"), nextMode, true);

        for (const t of data.tools || []) {
          if (t.category === cat && t.source !== "tool_override") {
            affectedPrev.push({ t, eff: t.effective_mode, src: t.source });
            t.effective_mode = nextMode;
            t.source = "category_default";
            updateToolRowDom(t.name, t, false);
          }
        }

        try {
          await api.setCategoryPermission(token, cat, nextMode);
          pendingCats.delete(cat);
          applySegVisual(catCard?.querySelector(".perm-cat-head .perm-mode-seg"), nextMode, false);
          notifyPermissionSync({ category: cat, mode: nextMode });
          toast(`${cat} default → ${nextMode.replace(/_/g, " ")}`, "ok");
        } catch (err) {
          pendingCats.delete(cat);
          if (prevDefault) data.category_defaults[cat] = prevDefault;
          else delete data.category_defaults[cat];
          applySegVisual(catCard?.querySelector(".perm-cat-head .perm-mode-seg"), prevDefault, false);
          for (const item of affectedPrev) {
            item.t.effective_mode = item.eff;
            item.t.source = item.src;
            updateToolRowDom(item.t.name, item.t, false);
          }
          toast(`Failed to save ${cat}: ${err.message}`, "err");
        }
      });
    });

    root.querySelector("#perm-audit-btn")?.addEventListener("click", async () => {
      auditOpen = !auditOpen;
      if (auditOpen) {
        try {
          const a = await api.permissionAudit(token, 25);
          auditItems = a.items || [];
        } catch {
          auditItems = [];
        }
      }
      render();
    });

    root.querySelector("#perm-export-btn")?.addEventListener("click", async () => {
      try {
        const bundle = await api.exportPermissions(token);
        await navigator.clipboard?.writeText(JSON.stringify(bundle, null, 2));
        toast("Permission bundle copied to clipboard", "ok");
      } catch (err) {
        toast(`Export failed: ${err.message}`, "err");
      }
    });

    root.querySelector("#perm-import-btn")?.addEventListener("click", async () => {
      const raw = prompt("Paste exported permission JSON bundle to import:");
      if (!raw) return;
      try {
        const parsed = JSON.parse(raw);
        const res = await api.importPermissions(token, parsed);
        toast(`Imported ${res.applied_tools} tool and ${res.applied_categories} category rules`, "ok");
        notifyPermissionSync({ imported: true });
        await load({ silent: true });
      } catch (err) {
        toast(`Import failed: ${err.message}`, "err");
      }
    });
  }

  // Cross-tab instant synchronization without page reload
  window.addEventListener("storage", (e) => {
    if (e.key === "liteagent_perm_sync_ping" && data && !root.closest(".hidden")) {
      load({ silent: true });
    }
  });

  return { load };
}
