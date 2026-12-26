# LiteAgent Voice Assistant & "Hey Lite" Wake Word Setup

LiteAgent supports modular local voice interaction (microphone capture, Voice Activity Detection, acoustic wake-word detection, Speech-to-Text, Text-to-Speech, and command orchestration) across Web, Desktop, and Mobile — with **zero forced cloud audio streaming** and **zero bypassed permissions**.

---

## 1. Wake Word Engine Evaluation & Licensing

| Engine | License | Key / Cloud Required? | Offline? | Custom `"Hey Lite"` | Role in LiteAgent |
|---|---|---|---|---|---|
| **openWakeWord + onnxruntime** | Framework: **Apache 2.0** (pretrained community models: **CC BY-NC-SA 4.0**; custom-trained `.onnx` owned by creator) | **No** | **Yes** | Yes (`hey_lite.onnx`) | **Primary default engine** |
| **Picovoice Porcupine** | Commercial / free tier requires Picovoice account & **AccessKey** | Yes (AccessKey) | Yes | Yes (`.ppn` per platform) | Not bundled (documented optional alternative) |
| **Browser Web Speech API** | Browser-native | Varies (Chrome/Edge may route to cloud) | Not guaranteed | Text match only — **NOT** acoustic wake-word | **Fallback STT only** for Push-to-Talk when `faster-whisper` isn't installed |

> LiteAgent **never** uses a generic speech-to-text API as a fake wake-word detector.

---

## 2. Optional Dependencies & Installation

Keep core Hub idle RSS `< 300 MB` by installing voice extras only when needed:

```bash
# Local STT (faster-whisper INT8) + local TTS (piper-tts ONNX)
uv sync --extra voice

# Local acoustic wake-word detection (openWakeWord + ONNX Runtime + local microphone)
uv sync --extra wakeword
```

### Environment Variables

```env
# Optional Piper ONNX voice file path
LITEAGENT_PIPER_MODEL_PATH=data/models/en_US-lessac-medium.onnx

# Optional custom openWakeWord model path for "Hey Lite"
LITEAGENT_WAKEWORD_MODEL_PATH=data/models/hey_lite.onnx
```

---

## 3. Training or Placing `hey_lite.onnx`

1. Train a custom ONNX model for `"Hey Lite"` using the open-source [openWakeWord training pipeline](https://github.com/dscripka/openWakeWord) (runs locally or in a Colab notebook).
2. Save the exported ONNX file to:
   - `data/models/hey_lite.onnx`, **or**
   - Any path set in `LITEAGENT_WAKEWORD_MODEL_PATH`.
3. Restart the Hub (or check `GET /api/v1/voice/status`) to confirm:
   ```json
   {
     "wakeword_package_installed": true,
     "wakeword_model_exists": true,
     "wakeword_available": true
   }
   ```

---

## 4. Running on Each Platform

### Desktop (100% Local Always-Listening Wake Word)
```bash
# Ensure Hub is running on http://127.0.0.1:8000
uv run --no-sync python scripts/desktop_wakeword.py
```
- Processes ambient audio **100% locally** using `sounddevice` + `openWakeWord` + `EnergyVAD`.
- Zero bytes leave the PC until `"Hey Lite"` triggers activation.
- Supports minimizing the LiteAgent window while running (releases the microphone immediately on exit or `Ctrl+C`).

### Web Application
- Open **Settings → Voice Assistant** to configure wake word, Push-to-Talk vs Continuous mode, TTS voice/language/speed, silence timeout, and microphone device.
- **Privacy:** The Web client releases all `MediaStream` tracks immediately when disabled, muted, or unloaded.
- **Acoustic Wake Word:** Only connects to `WS /api/v1/voice/wakeword` when the Hub reports `wakeword_available: true` (i.e., `openwakeword` + `hey_lite.onnx` installed). Otherwise it honestly uses **Push-to-Talk** mode.
- **Browser Compatibility:** `MediaRecorder` / `getUserMedia` works in modern Chrome, Edge, Firefox, and Safari over `https://` or `http://127.0.0.1`. `SpeechRecognition` fallback is not available in every browser (e.g., Firefox).

### Mobile (Android & iOS) — Honest Platform Restrictions
- **Android:** Foreground Push-to-Talk and voice settings work with `RECORD_AUDIO` permission. True continuous background wake-word listening requires a dedicated **Android Foreground Service** with a persistent notification (and battery-optimization exemption).
- **iOS:** Apple strictly prohibits continuous background microphone capture for third-party assistant apps. **Foreground Push-to-Talk & Apple Shortcuts** are supported; **always-on background wake-word listening is not claimed or enabled on iOS**.

---

## 5. Security & Permissions

- Every voice command is sent through LiteAgent's normal `/api/v1/chat/stream` pipeline.
- **Tool permissions (`Always Allow`, `Ask Me`, `Always Reject`), master `disable-all`, and `Emergency Stop` are strictly enforced** — voice never bypasses security gates.
- Sensitive Tier 2 actions display the normal HITL confirmation card **and** emit a spoken confirmation cue when TTS is enabled.
- Audio recordings are **never saved** to disk unless explicitly enabled (`save_recordings`).
- Voice settings are isolated per user token (`user_voice_settings` SQLite table, schema v7).
