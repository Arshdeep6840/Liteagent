// Modular Web Voice Assistant & "Hey Lite" Wake Word controller (zero fake detection).
import { api } from "./api.js";
import { icon } from "./icons.js";
import { escapeHtml } from "./markdown.js";

const DEFAULT_SETTINGS = {
  enabled: false,
  wake_word_enabled: false,
  wake_phrase: "Hey Lite",
  mode: "push_to_talk",
  tts_enabled: true,
  microphone_id: "",
  language: "en-US",
  voice_name: "",
  speech_speed: 1.0,
  silence_timeout_ms: 1500,
  save_recordings: false,
  wake_word_threshold: 0.5,
};

const LANGUAGES = [
  ["en-US", "English (US)"],
  ["en-IN", "English (India)"],
  ["en-GB", "English (UK)"],
  ["hi-IN", "Hindi (India)"],
  ["pa-IN", "Punjabi (India)"],
];

export function createVoiceAssistant({
  getToken,
  micBtn,
  statusPill,
  settingsRoot,
  onCommand,
  toast,
}) {
  let settings = { ...DEFAULT_SETTINGS };
  let engineStatus = null;
  let state = "idle"; // idle | listening | processing | speaking | error
  let micPerm = "prompt"; // granted | denied | prompt | unsupported
  let mics = [];
  let mediaStream = null;
  let audioCtx = null;
  let recorder = null;
  let recChunks = [];
  let vadTimer = null;
  let speechRec = null;
  let activeAudio = null;
  let wakeWs = null;
  let wakeStream = null;
  let wakeCtx = null;
  let wakeProc = null;
  let lastCommand = "";
  let lastCommandTs = 0;
  let muted = false;
  let speakingResolve = null;
  const listeners = { onState: null, onLevel: null, onError: null };

  function setState(next, message = "") {
    state = next;
    listeners.onState?.(next, message);
    if (micBtn) {
      micBtn.dataset.voiceState = next;
      micBtn.classList.toggle("listening", next === "listening");
      micBtn.classList.toggle("speaking", next === "speaking");
      micBtn.classList.toggle("processing", next === "processing");
      micBtn.innerHTML =
        next === "speaking"
          ? icon("volumeX")
          : next === "listening"
            ? icon("square", "icon-sm")
            : icon("mic");
      micBtn.title =
        next === "listening"
          ? "Stop listening"
          : next === "speaking"
            ? "Interrupt speech"
            : next === "processing"
              ? "Processing voice command…"
              : settings.enabled
                ? `Voice command (${settings.wake_phrase})`
                : "Enable voice assistant in Settings";
      micBtn.classList.toggle("hidden", !settings.enabled && next === "idle");
    }
    if (statusPill) {
      if (next === "idle" && !wakeWs) {
        statusPill.classList.add("hidden");
        statusPill.innerHTML = "";
      } else {
        const label =
          message ||
          (next === "listening"
            ? "Listening…"
            : next === "processing"
              ? "Processing…"
              : next === "speaking"
                ? "Speaking… (click mic to interrupt)"
                : next === "error"
                  ? "Voice error"
                  : wakeWs
                    ? `Wake word active: "${settings.wake_phrase}"`
                    : "");
        if (!label) {
          statusPill.classList.add("hidden");
        } else {
          statusPill.className = `voice-state-pill ${next}`;
          statusPill.innerHTML =
            `<span class="voice-dot"></span>` +
            `<span>${escapeHtml(label)}</span>` +
            (next === "listening" || next === "speaking"
              ? `<button type="button" class="voice-pill-cancel" aria-label="Cancel">${icon("x", "icon-xs")}</button>`
              : "");
          statusPill.querySelector(".voice-pill-cancel")?.addEventListener("click", () => {
            if (state === "speaking") interruptSpeech();
            else stopListening(true);
          });
        }
      }
    }
  }

  async function refreshMicInfo() {
    if (!navigator.mediaDevices?.getUserMedia) {
      micPerm = "unsupported";
      mics = [];
      return;
    }
    try {
      if (navigator.permissions?.query) {
        const st = await navigator.permissions.query({ name: "microphone" });
        micPerm = st.state;
        st.onchange = () => {
          micPerm = st.state;
          renderSettings();
        };
      }
    } catch {
      // Safari/Firefox may not support permissions query for microphone
    }
    try {
      const devices = await navigator.mediaDevices.enumerateDevices();
      mics = devices.filter((d) => d.kind === "audioinput");
    } catch {
      mics = [];
    }
  }

  async function load({ render = true } = {}) {
    const token = getToken();
    if (!token) {
      if (render) renderSettings();
      return;
    }
    try {
      const [st, cfg] = await Promise.all([
        api.voiceStatus(token).catch(() => null),
        api.getVoiceSettings(token).catch(() => null),
      ]);
      if (st) engineStatus = st;
      if (cfg) settings = { ...DEFAULT_SETTINGS, ...cfg };
    } catch {
      // retain defaults
    }
    await refreshMicInfo();
    setState("idle");
    syncWakeWordLifecycle();
    if (render) renderSettings();
  }

  async function persistSettings(patch) {
    const prev = { ...settings };
    const nextPatch = { ...patch };
    if (patch.wake_word_enabled === true && settings.mode !== "continuous") {
      nextPatch.mode = "continuous";
      nextPatch.enabled = true;
    }
    settings = { ...settings, ...nextPatch };
    setState(state);
    renderSettings();
    const token = getToken();
    if (!token) return;
    try {
      const saved = await api.saveVoiceSettings(token, settings);
      settings = { ...DEFAULT_SETTINGS, ...saved };
      syncWakeWordLifecycle();
      toast("Voice settings saved", "ok");
    } catch (err) {
      settings = prev;
      renderSettings();
      toast(`Could not save voice settings: ${err.message}`, "err");
    }
  }

  function releaseCapture() {
    if (vadTimer) {
      clearInterval(vadTimer);
      vadTimer = null;
    }
    if (recorder && recorder.state !== "inactive") {
      try {
        recorder.stop();
      } catch {
        // ignore
      }
    }
    recorder = null;
    if (speechRec) {
      try {
        speechRec.onresult = null;
        speechRec.onerror = null;
        speechRec.onend = null;
        speechRec.stop();
      } catch {
        // ignore
      }
      speechRec = null;
    }
    if (audioCtx) {
      try {
        audioCtx.close();
      } catch {
        // ignore
      }
      audioCtx = null;
    }
    if (mediaStream) {
      mediaStream.getTracks().forEach((t) => t.stop());
      mediaStream = null;
    }
  }

  function stopWakeWord() {
    if (wakeProc) {
      try {
        wakeProc.disconnect();
      } catch {
        // ignore
      }
      wakeProc = null;
    }
    if (wakeCtx) {
      try {
        wakeCtx.close();
      } catch {
        // ignore
      }
      wakeCtx = null;
    }
    if (wakeStream) {
      wakeStream.getTracks().forEach((t) => t.stop());
      wakeStream = null;
    }
    if (wakeWs) {
      try {
        wakeWs.send(JSON.stringify({ type: "stop" }));
        wakeWs.close();
      } catch {
        // ignore
      }
      wakeWs = null;
    }
  }

  function downsampleFloatToPcm16(input, inputRate, targetRate = 16000) {
    if (inputRate === targetRate) {
      const out = new Int16Array(input.length);
      for (let i = 0; i < input.length; i++) {
        const s = Math.max(-1, Math.min(1, input[i]));
        out[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
      }
      return out.buffer;
    }
    const ratio = inputRate / targetRate;
    const len = Math.floor(input.length / ratio);
    const out = new Int16Array(len);
    for (let i = 0; i < len; i++) {
      const idx = Math.floor(i * ratio);
      const s = Math.max(-1, Math.min(1, input[idx]));
      out[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
    }
    return out.buffer;
  }

  async function startWakeWordIfEligible() {
    if (wakeWs || document.hidden) return;
    if (!settings.enabled || !settings.wake_word_enabled || settings.mode !== "continuous") return;
    if (!engineStatus?.wakeword_available) return;
    const token = getToken();
    if (!token || !navigator.mediaDevices?.getUserMedia) return;

    try {
      const proto = location.protocol === "https:" ? "wss:" : "ws:";
      const ws = new WebSocket(`${proto}//${location.host}/api/v1/voice/wakeword`);
      ws.binaryType = "arraybuffer";
      wakeWs = ws;

      ws.onopen = async () => {
        ws.send(JSON.stringify({ type: "auth", token }));
      };
      ws.onmessage = async (ev) => {
        let msg = {};
        try {
          msg = JSON.parse(ev.data);
        } catch {
          return;
        }
        if (msg.type === "ready") {
          try {
            wakeStream = await navigator.mediaDevices.getUserMedia({
              audio: settings.microphone_id
                ? { deviceId: { exact: settings.microphone_id } }
                : true,
            });
            micPerm = "granted";
            wakeCtx = new (window.AudioContext || window.webkitAudioContext)();
            const src = wakeCtx.createMediaStreamSource(wakeStream);
            const proc = wakeCtx.createScriptProcessor(4096, 1, 1);
            wakeProc = proc;
            proc.onaudioprocess = (ae) => {
              if (!wakeWs || wakeWs.readyState !== 1 || state !== "idle") return;
              const pcm = downsampleFloatToPcm16(ae.inputBuffer.getChannelData(0), wakeCtx.sampleRate);
              wakeWs.send(pcm);
            };
            src.connect(proc);
            proc.connect(wakeCtx.destination);
            setState("idle");
          } catch (err) {
            micPerm = "denied";
            stopWakeWord();
            toast(`Microphone access denied: ${err.message}`, "err");
          }
        } else if (msg.type === "wake_detected") {
          if (state === "idle") {
            startListening();
          }
        } else if (msg.type === "unavailable" || msg.type === "error") {
          stopWakeWord();
          toast(msg.detail || "Wake-word engine unavailable", "err");
        }
      };
      ws.onclose = () => {
        stopWakeWord();
        setState(state);
      };
      ws.onerror = () => {
        stopWakeWord();
      };
    } catch {
      stopWakeWord();
    }
  }

  function syncWakeWordLifecycle() {
    if (
      settings.enabled &&
      settings.wake_word_enabled &&
      settings.mode === "continuous" &&
      engineStatus?.wakeword_available &&
      !document.hidden
    ) {
      startWakeWordIfEligible();
    } else {
      stopWakeWord();
    }
  }

  async function dispatchRecognizedText(rawText) {
    const cleanedRaw = String(rawText || "").trim();
    if (!cleanedRaw) {
      setState("idle");
      return;
    }
    const token = getToken();
    let finalCmd = cleanedRaw;
    try {
      const prep = await api.prepareVoiceCommand(token, cleanedRaw, settings.wake_phrase);
      if (prep.deduplicated) {
        setState("idle");
        return;
      }
      finalCmd = prep.command_text || "";
    } catch {
      finalCmd = cleanedRaw.replace(
        new RegExp(`^\\s*(?:hey[\\s,]+lite|hey[\\s,]+light|hi[\\s,]+lite)[\\s,.:;!?-]*`, "i"),
        ""
      ).trim();
    }
    if (!finalCmd) {
      setState("idle");
      return;
    }
    const now = Date.now();
    if (finalCmd.toLowerCase() === lastCommand && now - lastCommandTs < 2000) {
      setState("idle");
      return;
    }
    lastCommand = finalCmd.toLowerCase();
    lastCommandTs = now;
    setState("idle");
    onCommand?.(finalCmd);
  }

  function startBrowserSpeechFallback() {
    const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRec) {
      setState("error", "Speech recognition unsupported in this browser");
      toast("Install faster-whisper on the Hub or use Chrome/Edge for voice input.", "err");
      setTimeout(() => setState("idle"), 2500);
      return;
    }
    const rec = new SpeechRec();
    speechRec = rec;
    rec.lang = settings.language || "en-US";
    rec.interimResults = false;
    rec.maxAlternatives = 1;
    let transcript = "";
    setState("listening", "Listening…");

    rec.onresult = (ev) => {
      transcript = ev.results?.[0]?.[0]?.transcript || "";
    };
    rec.onerror = (ev) => {
      if (ev.error === "not-allowed") {
        micPerm = "denied";
        renderSettings();
        toast("Microphone permission denied.", "err");
      } else if (ev.error !== "aborted" && ev.error !== "no-speech") {
        toast(`Voice error: ${ev.error}`, "err");
      }
      releaseCapture();
      setState("idle");
    };
    rec.onend = () => {
      speechRec = null;
      releaseCapture();
      if (transcript) {
        setState("processing", "Sending command…");
        dispatchRecognizedText(transcript);
      } else {
        setState("idle");
      }
    };
    try {
      rec.start();
    } catch (err) {
      releaseCapture();
      setState("error", "Could not start microphone");
      toast(err.message, "err");
      setTimeout(() => setState("idle"), 2000);
    }
  }

  async function startListening() {
    // Ensure we never have overlapping capture sessions.
    if (state === "processing") return;
    if (state === "speaking") {
      interruptSpeech();
    }
    if (state === "listening") {
      stopListening(false);
      return;
    }
    if (muted) {
      toast("Microphone is muted. Unmute to speak.", "err");
      return;
    }
    const token = getToken();
    if (!token) {
      toast("Generate or paste a personal token first.", "err");
      listeners.onError?.("Connect or generate a personal token first.");
      return;
    }
    // If Hub faster-whisper is not installed, fall back cleanly to browser SpeechRecognition.
    if (!engineStatus?.stt_available) {
      startBrowserSpeechFallback();
      return;
    }
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      setState("error", "Microphone capture unavailable");
      toast("Browser microphone capture is unavailable.", "err");
      setTimeout(() => setState("idle"), 2000);
      return;
    }
    try {
      mediaStream = await navigator.mediaDevices.getUserMedia({
        audio: settings.microphone_id
          ? { deviceId: { exact: settings.microphone_id } }
          : true,
      });
      micPerm = "granted";
      await refreshMicInfo();
      recChunks = [];
      recorder = new MediaRecorder(mediaStream);
      recorder.ondataavailable = (ev) => {
        if (ev.data && ev.data.size > 0) recChunks.push(ev.data);
      };
      recorder.onstop = async () => {
        const chunks = recChunks.slice();
        recChunks = [];
        releaseCapture();
        if (!chunks.length) {
          setState("idle");
          return;
        }
        setState("processing", "Transcribing locally…");
        try {
          const blob = new Blob(chunks, { type: "audio/webm" });
          const res = await api.transcribeAudio(token, blob, "command.webm");
          await dispatchRecognizedText(res.text || "");
        } catch (err) {
          setState("error", "Transcription failed");
          toast(err.message, "err");
          setTimeout(() => setState("idle"), 2000);
        }
      };

      // Client-side RMS VAD auto-stop on silence timeout.
      audioCtx = new (window.AudioContext || window.webkitAudioContext)();
      const src = audioCtx.createMediaStreamSource(mediaStream);
      const analyser = audioCtx.createAnalyser();
      analyser.fftSize = 512;
      src.connect(analyser);
      const buf = new Uint8Array(analyser.fftSize);
      let heardSpeech = false;
      let lastVoiceAt = Date.now();
      const timeoutMs = Number(settings.silence_timeout_ms || 1500);
      const startAt = Date.now();

      vadTimer = setInterval(() => {
        analyser.getByteTimeDomainData(buf);
        let sum = 0;
        for (let i = 0; i < buf.length; i++) {
          const n = (buf[i] - 128) / 128;
          sum += n * n;
        }
        const rms = Math.sqrt(sum / buf.length);
        listeners.onLevel?.(Math.min(1, rms * 6));
        const now = Date.now();
        if (rms > 0.035) {
          heardSpeech = true;
          lastVoiceAt = now;
        }
        if ((heardSpeech && now - lastVoiceAt >= timeoutMs) || now - startAt >= 15000) {
          stopListening(false);
        }
      }, 80);

      recorder.start();
      setState("listening", "Listening…");
    } catch (err) {
      micPerm = err.name === "NotAllowedError" ? "denied" : micPerm;
      renderSettings();
      releaseCapture();
      const errMsg = err.name === "NotAllowedError"
        ? "Microphone permission denied. Allow mic access in browser settings."
        : `Microphone error: ${err.message}`;
      setState("error", errMsg);
      listeners.onError?.(errMsg);
      toast(errMsg, "err");
      setTimeout(() => { if (state === "error") setState("idle"); }, 2800);
    }
  }

  function stopListening(cancel = false) {
    if (cancel) {
      recChunks = [];
      if (recorder) recorder.onstop = null;
      releaseCapture();
      setState("idle");
      return;
    }
    if (speechRec) {
      try {
        speechRec.stop();
      } catch {
        releaseCapture();
        setState("idle");
      }
      return;
    }
    if (recorder && recorder.state !== "inactive") {
      recorder.stop();
    } else {
      releaseCapture();
      setState("idle");
    }
  }

  function interruptSpeech() {
    if (activeAudio) {
      try {
        activeAudio.pause();
        activeAudio.src = "";
      } catch {
        // ignore
      }
      activeAudio = null;
    }
    if (window.speechSynthesis) {
      try {
        window.speechSynthesis.cancel();
      } catch {
        // ignore
      }
    }
    if (state === "speaking") setState("idle");
    if (speakingResolve) {
      const done = speakingResolve;
      speakingResolve = null;
      done();
    }
  }

  async function speak(text, { force = false } = {}) {
    if (!force && (!settings.enabled || !settings.tts_enabled)) return;
    const clean = String(text || "")
      .replace(/```[\s\S]*?```/g, " Code block omitted. ")
      .replace(/\[([^\]]+)\]\(([^)]+)\)/g, "$1")
      .replace(/[#*_`>~]/g, "")
      .trim()
      .slice(0, 1500);
    if (!clean) return;
    interruptSpeech();
    setState("speaking", "Speaking…");

    const token = getToken();
    const finishSpeaking = () => {
      if (state === "speaking") setState("idle");
      if (speakingResolve) {
        const done = speakingResolve;
        speakingResolve = null;
        done();
      }
    };
    const donePromise = new Promise((resolve) => {
      speakingResolve = resolve;
    });

    if (engineStatus?.tts_available && token) {
      try {
        const blob = await api.speakText(token, clean);
        const url = URL.createObjectURL(blob);
        const audio = new Audio(url);
        audio.playbackRate = Number(settings.speech_speed || 1.0);
        activeAudio = audio;
        audio.onended = () => {
          URL.revokeObjectURL(url);
          activeAudio = null;
          finishSpeaking();
        };
        audio.onerror = () => {
          URL.revokeObjectURL(url);
          activeAudio = null;
          finishSpeaking();
        };
        await audio.play();
        return donePromise;
      } catch {
        // Fall through to browser speechSynthesis
      }
    }
    if (!window.speechSynthesis) {
      finishSpeaking();
      return donePromise;
    }
    const utt = new SpeechSynthesisUtterance(clean);
    utt.lang = settings.language || "en-US";
    utt.rate = Number(settings.speech_speed || 1.0);
    if (settings.voice_name) {
      const match = window.speechSynthesis.getVoices().find((v) => v.name === settings.voice_name);
      if (match) utt.voice = match;
    }
    utt.onend = finishSpeaking;
    utt.onerror = finishSpeaking;
    window.speechSynthesis.speak(utt);
    return donePromise;
  }

  function renderSettings() {
    if (!settingsRoot) return;
    const token = getToken();
    if (!token) {
      settingsRoot.innerHTML = `<div class="panel-section"><span style="font-size:0.84rem;color:var(--text-muted);">Generate or paste a personal token in the General tab to save voice preferences privately.</span></div>`;
      return;
    }
    const voices = window.speechSynthesis ? window.speechSynthesis.getVoices() : [];
    const sttBadge = engineStatus?.stt_available
      ? `<span class="voice-badge ok">faster-whisper ready</span>`
      : `<span class="voice-badge warn">Browser fallback</span>`;
    const ttsBadge = engineStatus?.tts_available
      ? `<span class="voice-badge ok">piper-tts ready</span>`
      : `<span class="voice-badge warn">Browser speechSynthesis</span>`;
    const wwBadge = engineStatus?.wakeword_available
      ? `<span class="voice-badge ok">openWakeWord model ready</span>`
      : `<span class="voice-badge warn">No hey_lite.onnx model</span>`;
    const permClass = micPerm === "granted" ? "ok" : micPerm === "denied" ? "err" : "warn";

    settingsRoot.innerHTML = `
      <div class="voice-status-box">
        <div class="voice-status-row"><span>Microphone permission</span><span class="voice-badge ${permClass}">${escapeHtml(micPerm)}</span></div>
        <div class="voice-status-row"><span>Acoustic wake word</span>${wwBadge}</div>
        <div class="voice-status-row"><span>Speech-to-Text</span>${sttBadge}</div>
        <div class="voice-status-row"><span>Text-to-Speech</span>${ttsBadge}</div>
        ${
          !engineStatus?.wakeword_available
            ? `<div class="voice-note">Continuous acoustic wake-word requires <code>openwakeword</code> + <code>data/models/hey_lite.onnx</code> (see <code>docs/VOICE_SETUP.md</code>). Push-to-talk works right away.</div>`
            : ""
        }
      </div>

      <label class="voice-toggle-row">
        <span><strong>Enable Voice Assistant</strong><small>Show microphone button &amp; allow voice commands</small></span>
        <input id="vs-enabled" type="checkbox" ${settings.enabled ? "checked" : ""} />
      </label>
      <label class="voice-toggle-row">
        <span><strong>Enable Wake Word</strong><small>Local acoustic detection only (never fakes STT wake word)</small></span>
        <input id="vs-wake" type="checkbox" ${settings.wake_word_enabled ? "checked" : ""} />
      </label>
      <label class="voice-toggle-row">
        <span><strong>Voice Responses (TTS)</strong><small>Speak replies aloud; click mic or X to interrupt</small></span>
        <input id="vs-tts" type="checkbox" ${settings.tts_enabled ? "checked" : ""} />
      </label>

      <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px;">
        <div class="field">
          <div class="field-label"><span>Wake Phrase</span></div>
          <input id="vs-phrase" class="input" value="${escapeHtml(settings.wake_phrase)}" maxlength="64" />
        </div>
        <div class="field">
          <div class="field-label"><span>Listening Mode</span></div>
          <select id="vs-mode" class="input">
            <option value="push_to_talk" ${settings.mode === "push_to_talk" ? "selected" : ""}>Push-to-talk</option>
            <option value="continuous" ${settings.mode === "continuous" ? "selected" : ""}>Continuous wake word</option>
          </select>
        </div>
        <div class="field">
          <div class="field-label"><span>Language</span></div>
          <select id="vs-lang" class="input">
            ${LANGUAGES.map(([v, l]) => `<option value="${v}" ${settings.language === v ? "selected" : ""}>${escapeHtml(l)}</option>`).join("")}
          </select>
        </div>
        <div class="field">
          <div class="field-label"><span>Microphone</span></div>
          <select id="vs-mic" class="input">
            <option value="">System default</option>
            ${mics.map((m, idx) => `<option value="${escapeHtml(m.deviceId)}" ${settings.microphone_id === m.deviceId ? "selected" : ""}>${escapeHtml(m.label || `Microphone ${idx + 1}`)}</option>`).join("")}
          </select>
        </div>
      </div>

      <div class="field">
        <div class="field-label"><span>Voice Selection</span></div>
        <select id="vs-voice" class="input">
          <option value="">System / Default voice</option>
          ${voices.slice(0, 40).map((v) => `<option value="${escapeHtml(v.name)}" ${settings.voice_name === v.name ? "selected" : ""}>${escapeHtml(v.name)} (${escapeHtml(v.lang)})</option>`).join("")}
        </select>
      </div>

      <div style="display:grid;grid-template-columns:1fr 1fr;gap:12px;">
        <div class="field">
          <div class="field-label"><span>Speech Speed</span><span id="vs-speed-val" class="mono">${Number(settings.speech_speed).toFixed(1)}×</span></div>
          <input id="vs-speed" type="range" min="0.5" max="2.0" step="0.1" value="${settings.speech_speed}" />
        </div>
        <div class="field">
          <div class="field-label"><span>Silence Timeout</span><span id="vs-sil-val" class="mono">${settings.silence_timeout_ms} ms</span></div>
          <input id="vs-sil" type="range" min="500" max="5000" step="100" value="${settings.silence_timeout_ms}" />
        </div>
      </div>

      <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:4px;">
        <button type="button" id="vs-perm-btn" class="btn btn-sm btn-secondary">Request Mic Permission</button>
        <button type="button" id="vs-test-tts-btn" class="btn btn-sm btn-ghost">Test Voice</button>
      </div>`;

    const bind = (id, key, fn = (el) => el.value) => {
      const el = settingsRoot.querySelector(`#${id}`);
      if (el) el.onchange = () => persistSettings({ [key]: fn(el) });
    };
    bind("vs-enabled", "enabled", (el) => el.checked);
    bind("vs-wake", "wake_word_enabled", (el) => el.checked);
    bind("vs-tts", "tts_enabled", (el) => el.checked);
    bind("vs-phrase", "wake_phrase", (el) => el.value.trim() || "Hey Lite");
    bind("vs-mode", "mode");
    bind("vs-lang", "language");
    bind("vs-mic", "microphone_id");
    bind("vs-voice", "voice_name");
    const speedEl = settingsRoot.querySelector("#vs-speed");
    if (speedEl) {
      speedEl.oninput = () => {
        const lbl = settingsRoot.querySelector("#vs-speed-val");
        if (lbl) lbl.textContent = `${Number(speedEl.value).toFixed(1)}×`;
      };
      speedEl.onchange = () => persistSettings({ speech_speed: Number(speedEl.value) });
    }
    const silEl = settingsRoot.querySelector("#vs-sil");
    if (silEl) {
      silEl.oninput = () => {
        const lbl = settingsRoot.querySelector("#vs-sil-val");
        if (lbl) lbl.textContent = `${silEl.value} ms`;
      };
      silEl.onchange = () => persistSettings({ silence_timeout_ms: Number(silEl.value) });
    }
    settingsRoot.querySelector("#vs-perm-btn")?.addEventListener("click", async () => {
      if (!navigator.mediaDevices?.getUserMedia) {
        toast("Microphone API unavailable in this browser.", "err");
        return;
      }
      try {
        const s = await navigator.mediaDevices.getUserMedia({ audio: true });
        s.getTracks().forEach((t) => t.stop());
        micPerm = "granted";
        await refreshMicInfo();
        renderSettings();
        toast("Microphone permission granted", "ok");
      } catch (err) {
        micPerm = "denied";
        renderSettings();
        toast(`Microphone denied: ${err.message}`, "err");
      }
    });
    settingsRoot.querySelector("#vs-test-tts-btn")?.addEventListener("click", () => {
      const prev = settings.enabled;
      settings.enabled = true;
      speak(`Hello from ${settings.wake_phrase || "LiteAgent"}. Voice responses are ready.`);
      settings.enabled = prev;
    });
  }

  micBtn?.addEventListener("click", startListening);
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      stopWakeWord();
      if (state === "listening") stopListening(true);
    } else {
      syncWakeWordLifecycle();
    }
  });
  window.addEventListener("beforeunload", () => {
    stopWakeWord();
    releaseCapture();
    interruptSpeech();
  });

  return {
    load,
    speak,
    interruptSpeech,
    stopListening,
    startListening,
    persistSettings,
    isTtsEnabled: () => settings.enabled && settings.tts_enabled,
    getState: () => state,
    getSettings: () => ({ ...settings }),
    getEngineStatus: () => (engineStatus ? { ...engineStatus } : null),
    isWakeWordActive: () => Boolean(wakeWs),
    isMuted: () => muted,
    setMuted: (next) => {
      muted = Boolean(next);
      if (muted && state === "listening") stopListening(true);
      if (muted) stopWakeWord();
      else syncWakeWordLifecycle();
    },
    setListeners: ({ onState, onLevel, onError } = {}) => {
      listeners.onState = onState || null;
      listeners.onLevel = onLevel || null;
      listeners.onError = onError || null;
    },
  };
}
