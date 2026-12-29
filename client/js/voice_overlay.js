// Dedicated "Hey Lite" Voice Assistant Overlay (reuses voice.js, api.js & existing agent runtime).
import { api } from "./api.js";
import { icon } from "./icons.js";
import { escapeHtml, renderMarkdown } from "./markdown.js";

const WAVE_BARS = 20;

export function createVoiceOverlay({
  fabEl,
  voiceAssistant,
  getToken,
  getSessionId,
  setSessionId,
  getModelOverride,
  getMaxSteps,
  getTemperature,
  toast,
  onHistoryRefresh,
}) {
  let open = false;
  let continuous = false;
  let muted = false;
  let showHistory = false;
  let showKeyboard = false;
  let activeAbort = null;
  let overlayState = "idle"; // idle | listening | processing | speaking | error
  let transcriptText = "";
  let responseText = "";
  let errorText = "";
  let turns = []; // [{ role, text }]
  let pendingApproval = null;
  let waveRaf = null;
  let liveLevel = 0;

  // Build dedicated distraction-free overlay once.
  const overlay = document.createElement("div");
  overlay.id = "hey-lite-overlay";
  overlay.className = "hl-overlay hidden";
  overlay.setAttribute("role", "dialog");
  overlay.setAttribute("aria-modal", "true");
  overlay.setAttribute("aria-label", "Hey Lite Voice Assistant");
  overlay.innerHTML = `
    <div class="hl-backdrop"></div>
    <div class="hl-shell">
      <header class="hl-header">
        <div class="hl-brand">
          <span class="hl-brand-mark">${icon("logo")}</span>
          <span>Hey Lite</span>
          <span id="hl-wake-chip" class="hl-chip hidden">Wake word ready</span>
        </div>
        <div class="hl-header-actions">
          <button type="button" id="hl-continuous-btn" class="hl-icon-pill" title="Toggle continuous conversation">
            ${icon("refresh", "icon-sm")}
            <span>Continuous</span>
          </button>
          <button type="button" id="hl-history-btn" class="hl-circle-btn" title="Conversation history" aria-label="Conversation history">
            ${icon("message")}
          </button>
          <button type="button" id="hl-close-btn" class="hl-circle-btn" title="Close (Esc)" aria-label="Close voice assistant">
            ${icon("x")}
          </button>
        </div>
      </header>

      <main class="hl-stage">
        <button type="button" id="hl-orb-btn" class="hl-orb-wrap" aria-label="Tap to speak">
          <span class="hl-ring hl-ring-outer"></span>
          <span class="hl-ring hl-ring-mid"></span>
          <span class="hl-orb">
            <span class="hl-orb-core" id="hl-orb-icon">${icon("mic")}</span>
          </span>
        </button>

        <div id="hl-wave" class="hl-wave" aria-hidden="true">
          ${Array.from({ length: WAVE_BARS }, () => `<span class="hl-bar"></span>`).join("")}
        </div>

        <div id="hl-status-label" class="hl-status">Tap the orb to speak</div>
        <div id="hl-transcript" class="hl-transcript hidden"></div>
        <div id="hl-response" class="hl-response hidden"></div>
        <div id="hl-error-box" class="hl-error-box hidden">
          <span id="hl-error-text"></span>
          <button type="button" id="hl-retry-btn" class="btn btn-sm btn-primary">Retry</button>
        </div>
        <div id="hl-approval-slot" class="hl-approval-slot hidden"></div>
      </main>

      <aside id="hl-history-drawer" class="hl-history hidden" aria-label="Voice conversation turns">
        <div class="hl-history-head">
          <span>Session Turns</span>
          <button type="button" id="hl-history-close" class="icon-btn" aria-label="Close history">${icon("x", "icon-sm")}</button>
        </div>
        <div id="hl-history-list" class="hl-history-list"></div>
      </aside>

      <footer class="hl-footer">
        <form id="hl-kb-form" class="hl-kb-form hidden" autocomplete="off">
          <input id="hl-kb-input" class="hl-kb-input" type="text" placeholder="Type a command for Hey Lite…" aria-label="Type a voice command" />
          <button type="submit" class="hl-kb-send" aria-label="Send">${icon("arrowUp", "icon-sm")}</button>
        </form>
        <div class="hl-controls">
          <button type="button" id="hl-mute-btn" class="hl-ctrl-btn" title="Mute microphone" aria-label="Mute microphone">
            ${icon("mic")}
            <span>Mute</span>
          </button>
          <button type="button" id="hl-wake-btn" class="hl-ctrl-btn" title="Toggle wake word 'Hey Lite'" aria-label="Toggle wake word">
            ${icon("spark")}
            <span>Hey Lite</span>
          </button>
          <button type="button" id="hl-kb-toggle" class="hl-ctrl-btn" title="Type command" aria-label="Type command">
            ${icon("terminal")}
            <span>Type</span>
          </button>
          <button type="button" id="hl-end-btn" class="hl-ctrl-btn danger" title="Close voice assistant" aria-label="Close">
            ${icon("x")}
            <span>Close</span>
          </button>
        </div>
      </footer>
    </div>
  `;
  document.body.appendChild(overlay);

  const q = (id) => overlay.querySelector(`#${id}`);
  const els = {
    orbBtn: q("hl-orb-btn"),
    orbIcon: q("hl-orb-icon"),
    wave: q("hl-wave"),
    bars: Array.from(overlay.querySelectorAll(".hl-bar")),
    status: q("hl-status-label"),
    transcript: q("hl-transcript"),
    response: q("hl-response"),
    errorBox: q("hl-error-box"),
    errorText: q("hl-error-text"),
    retryBtn: q("hl-retry-btn"),
    approvalSlot: q("hl-approval-slot"),
    wakeChip: q("hl-wake-chip"),
    continuousBtn: q("hl-continuous-btn"),
    historyBtn: q("hl-history-btn"),
    historyDrawer: q("hl-history-drawer"),
    historyList: q("hl-history-list"),
    historyClose: q("hl-history-close"),
    kbForm: q("hl-kb-form"),
    kbInput: q("hl-kb-input"),
    kbToggle: q("hl-kb-toggle"),
    muteBtn: q("hl-mute-btn"),
    wakeBtn: q("hl-wake-btn"),
    closeBtn: q("hl-close-btn"),
    endBtn: q("hl-end-btn"),
  };

  function setVisualState(next, message = "") {
    overlayState = next;
    overlay.dataset.state = next;

    const statusText =
      message ||
      (next === "listening"
        ? "Listening…"
        : next === "processing"
          ? "Thinking…"
          : next === "speaking"
            ? "Speaking… (tap orb to interrupt)"
            : next === "error"
              ? "Something went wrong"
              : muted
                ? "Microphone muted"
                : "Tap the orb to speak");
    els.status.textContent = statusText;
    els.orbIcon.innerHTML =
      next === "speaking"
        ? icon("volume")
        : next === "listening"
          ? icon("square", "icon-sm")
          : next === "processing"
            ? icon("spark")
            : muted
              ? icon("micOff")
              : icon("mic");

    els.errorBox.classList.toggle("hidden", next !== "error");
    if (next === "error") els.errorText.textContent = errorText || message || "Voice error";
  }

  function syncChips() {
    const cfg = voiceAssistant.getSettings();
    const wakeOn = Boolean(cfg.wake_word_enabled);
    els.wakeChip.classList.toggle("hidden", !wakeOn);
    els.wakeBtn.classList.toggle("active", wakeOn);
    els.continuousBtn.classList.toggle("active", continuous);
    els.muteBtn.classList.toggle("active", muted);
    els.muteBtn.innerHTML = `${muted ? icon("micOff") : icon("mic")}<span>${muted ? "Unmute" : "Mute"}</span>`;
    els.historyDrawer.classList.toggle("hidden", !showHistory);
    els.historyBtn.classList.toggle("active", showHistory);
    els.kbForm.classList.toggle("hidden", !showKeyboard);
    els.kbToggle.classList.toggle("active", showKeyboard);
  }

  function renderHistory() {
    if (!turns.length) {
      els.historyList.innerHTML = `<div class="hl-empty">No voice turns yet.</div>`;
      return;
    }
    els.historyList.innerHTML = turns
      .map(
        (t) =>
          `<div class="hl-turn ${t.role}">` +
          `<div class="hl-turn-role">${t.role === "user" ? "You" : "LiteAgent"}</div>` +
          `<div class="hl-turn-text">${escapeHtml(t.text)}</div>` +
          `</div>`
      )
      .join("");
    els.historyList.scrollTop = els.historyList.scrollHeight;
  }

  function startWaveformLoop() {
    if (waveRaf) return;
    let phase = 0;
    const tick = () => {
      if (!open) {
        waveRaf = null;
        return;
      }
      phase += overlayState === "speaking" ? 0.16 : 0.08;
      for (let i = 0; i < els.bars.length; i++) {
        const norm = (i - (els.bars.length - 1) / 2) / (els.bars.length / 2);
        const envelope = Math.max(0.18, 1 - norm * norm * 0.72);
        let h = 6;
        if (overlayState === "listening") {
          const level = Math.max(0.12, liveLevel);
          const jitter = 0.65 + 0.35 * Math.sin(phase * 1.9 + i * 0.65);
          h = 8 + Math.round(envelope * level * jitter * 44);
        } else if (overlayState === "speaking") {
          h = 8 + Math.round(envelope * (0.45 + 0.45 * Math.abs(Math.sin(phase + i * 0.48))) * 36);
        } else if (overlayState === "processing") {
          h = 8 + Math.round((0.35 + 0.35 * Math.sin(phase * 1.4 + i * 0.5)) * 18);
        } else {
          h = 5 + Math.round(envelope * (0.15 + 0.1 * Math.sin(phase * 0.6 + i * 0.35)) * 12);
        }
        els.bars[i].style.height = `${h}px`;
      }
      liveLevel *= 0.86;
      waveRaf = requestAnimationFrame(tick);
    };
    waveRaf = requestAnimationFrame(tick);
  }

  function renderApproval(ap) {
    pendingApproval = ap;
    const toolLabel = String(ap.tool_name || "tool").replace(/_/g, " ");
    els.approvalSlot.classList.remove("hidden");
    els.approvalSlot.innerHTML = `
      <div class="hl-approval-card">
        <div class="hl-approval-title">${icon("shieldAlert", "icon-sm")} Confirmation needed: ${escapeHtml(toolLabel)}</div>
        <div class="hl-approval-args mono">${escapeHtml(JSON.stringify(ap.args || {}, null, 2))}</div>
        <div class="hl-approval-actions">
          <button type="button" id="hl-ap-reject" class="btn btn-sm btn-secondary">Reject</button>
          <button type="button" id="hl-ap-approve" class="btn btn-sm btn-primary">Approve Once</button>
        </div>
      </div>`;
    const decide = async (decision) => {
      const token = getToken();
      if (!token || !pendingApproval) return;
      const id = pendingApproval.approval_id;
      pendingApproval = null;
      els.approvalSlot.classList.add("hidden");
      try {
        await api.decideApproval(token, id, decision);
        toast(decision === "approve" ? "Action approved" : "Action rejected", "ok");
      } catch (err) {
        toast(`Approval failed: ${err.message}`, "err");
      }
    };
    els.approvalSlot.querySelector("#hl-ap-approve")?.addEventListener("click", () => decide("approve"));
    els.approvalSlot.querySelector("#hl-ap-reject")?.addEventListener("click", () => decide("reject"));
  }

  async function runVoiceCommand(commandText) {
    const clean = String(commandText || "").trim();
    if (!clean) return;
    const token = getToken();
    if (!token) {
      errorText = "Connect or generate a personal token in Settings first.";
      setVisualState("error", errorText);
      return;
    }

    transcriptText = clean;
    responseText = "";
    errorText = "";
    els.transcript.textContent = clean;
    els.transcript.classList.remove("hidden");
    els.response.textContent = "";
    els.response.classList.add("hidden");
    els.approvalSlot.classList.add("hidden");
    turns.push({ role: "user", text: clean });
    renderHistory();

    if (activeAbort) {
      try { activeAbort.abort(); } catch {}
    }
    activeAbort = new AbortController();
    setVisualState("processing", "Thinking…");

    const payload = {
      prompt: clean,
      session_id: getSessionId?.() || null,
      max_steps: getMaxSteps?.() || 10,
      temperature: getTemperature?.() ?? 0.2,
      ...(getModelOverride?.() ? { model_override: getModelOverride() } : {}),
    };

    try {
      await api.streamChat(token, payload, {
        signal: activeAbort.signal,
        onEvent(ev, data) {
          if (ev === "status") {
            if (data.session_id) setSessionId?.(data.session_id);
            if (data.stage === "calling_tool") setVisualState("processing", "Running tool…");
            else if (data.stage === "waiting_approval") setVisualState("processing", "Awaiting approval…");
          } else if (ev === "approval_required") {
            renderApproval(data);
            const label = String(data.tool_name || "action").replace(/_/g, " ");
            voiceAssistant.speak(`Confirmation needed to run ${label}.`, { force: true });
          } else if (ev === "token") {
            responseText += data.delta || "";
            els.response.innerHTML = renderMarkdown(responseText);
            els.response.classList.remove("hidden");
          } else if (ev === "error") {
            throw new Error(data.message || "Agent failed");
          }
        },
      });
      activeAbort = null;
      const finalReply = responseText.trim();
      if (finalReply) {
        turns.push({ role: "assistant", text: finalReply });
        renderHistory();
        onHistoryRefresh?.();
        setVisualState("speaking");
        await voiceAssistant.speak(finalReply, { force: true });
      }
      if (open && continuous && !muted && overlayState !== "error") {
        setVisualState("idle");
        setTimeout(() => {
          if (open && continuous && !muted && overlayState === "idle") {
            voiceAssistant.startListening();
          }
        }, 260);
      } else if (open && overlayState !== "error") {
        setVisualState("idle");
      }
    } catch (err) {
      activeAbort = null;
      if (err?.name === "AbortError") {
        if (open) setVisualState("idle");
        return;
      }
      errorText = err?.message || "Could not reach LiteAgent Hub.";
      setVisualState("error", errorText);
    }
  }

  function handleOrbClick() {
    if (overlayState === "speaking") {
      voiceAssistant.interruptSpeech();
      if (!muted) voiceAssistant.startListening();
      return;
    }
    if (overlayState === "processing") {
      if (activeAbort) activeAbort.abort();
      setVisualState("idle");
      return;
    }
    if (overlayState === "listening") {
      voiceAssistant.stopListening(false);
      return;
    }
    if (muted) {
      muted = false;
      voiceAssistant.setMuted(false);
      syncChips();
    }
    errorText = "";
    voiceAssistant.startListening();
  }

  function openOverlay({ autoListen = true } = {}) {
    if (open) return;
    open = true;
    overlay.classList.remove("hidden");
    document.body.classList.add("hl-open");
    voiceAssistant.setListeners({
      onState: (next, msg) => {
        if (!open) return;
        if (next === "listening" || next === "speaking" || next === "error") {
          if (next === "error") errorText = msg;
          setVisualState(next, msg);
        } else if (next === "processing") {
          setVisualState("processing", msg || "Transcribing…");
        } else if (!activeAbort && overlayState !== "error") {
          setVisualState("idle");
        }
      },
      onLevel: (lvl) => {
        liveLevel = Math.max(liveLevel, lvl);
      },
      onError: (msg) => {
        if (!open) return;
        errorText = msg;
        setVisualState("error", msg);
      },
    });
    syncChips();
    renderHistory();
    setVisualState("idle");
    startWaveformLoop();
    if (autoListen && !muted && getToken()) {
      setTimeout(() => {
        if (open && overlayState === "idle" && !muted) {
          voiceAssistant.startListening();
        }
      }, 180);
    }
  }

  function closeOverlay() {
    if (!open) return;
    open = false;
    overlay.classList.add("hidden");
    document.body.classList.remove("hl-open");
    if (activeAbort) {
      try { activeAbort.abort(); } catch {}
      activeAbort = null;
    }
    voiceAssistant.stopListening(true);
    voiceAssistant.interruptSpeech();
    voiceAssistant.setListeners({});
    if (waveRaf) {
      cancelAnimationFrame(waveRaf);
      waveRaf = null;
    }
  }

  // Bind controls
  fabEl?.addEventListener("click", () => openOverlay({ autoListen: true }));
  els.orbBtn.addEventListener("click", handleOrbClick);
  els.closeBtn.addEventListener("click", closeOverlay);
  els.endBtn.addEventListener("click", closeOverlay);
  els.retryBtn.addEventListener("click", () => {
    errorText = "";
    setVisualState("idle");
    if (!muted) voiceAssistant.startListening();
  });
  els.muteBtn.addEventListener("click", () => {
    muted = !muted;
    voiceAssistant.setMuted(muted);
    syncChips();
    setVisualState(muted ? "idle" : overlayState);
  });
  els.continuousBtn.addEventListener("click", () => {
    continuous = !continuous;
    syncChips();
    toast(continuous ? "Continuous conversation on" : "Continuous conversation off", "ok");
  });
  els.wakeBtn.addEventListener("click", async () => {
    const cfg = voiceAssistant.getSettings();
    const next = !cfg.wake_word_enabled;
    await voiceAssistant.persistSettings({
      wake_word_enabled: next,
      ...(next ? { enabled: true, mode: "continuous" } : {}),
    });
    syncChips();
  });
  els.historyBtn.addEventListener("click", () => {
    showHistory = !showHistory;
    syncChips();
  });
  els.historyClose.addEventListener("click", () => {
    showHistory = false;
    syncChips();
  });
  els.kbToggle.addEventListener("click", () => {
    showKeyboard = !showKeyboard;
    syncChips();
    if (showKeyboard) setTimeout(() => els.kbInput.focus(), 60);
  });
  els.kbForm.addEventListener("submit", (e) => {
    e.preventDefault();
    const val = els.kbInput.value.trim();
    if (!val) return;
    els.kbInput.value = "";
    runVoiceCommand(val);
  });

  // Keyboard shortcuts (desktop UX)
  window.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.shiftKey && e.key.toLowerCase() === "v") {
      e.preventDefault();
      if (open) closeOverlay();
      else openOverlay({ autoListen: true });
      return;
    }
    if (!open) return;
    if (e.key === "Escape") {
      e.preventDefault();
      closeOverlay();
    } else if (e.code === "Space" && document.activeElement !== els.kbInput) {
      e.preventDefault();
      handleOrbClick();
    }
  });

  return {
    open: openOverlay,
    close: closeOverlay,
    isOpen: () => open,
    handleRecognizedCommand: (cmd) => {
      if (open) {
        runVoiceCommand(cmd);
        return true;
      }
      return false;
    },
  };
}
