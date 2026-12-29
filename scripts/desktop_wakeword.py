"""100% local Desktop Wake-Word Listener ('Hey Lite') using openWakeWord + EnergyVAD.

Privacy guarantee:
- Ambient microphone audio stays 100% on-device while waiting for the wake phrase.
- Zero bytes are sent to the LiteAgent Hub or any cloud service while idle.
- Audio is only captured and uploaded to /api/v1/voice/transcribe AFTER wake detection.
- All commands pass through the normal /api/v1/chat/stream permission & HITL pipeline.

Requirements:
    uv sync --extra voice --extra wakeword
    Place your trained hey_lite.onnx at data/models/hey_lite.onnx
    (or set LITEAGENT_WAKEWORD_MODEL_PATH).
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import os
import sys
import wave
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from liteagent.desktop.notifications import DesktopNotificationBridge  # noqa: E402
from liteagent.voice.orchestrator import VoiceCommandOrchestrator  # noqa: E402
from liteagent.voice.vad import EnergyVAD  # noqa: E402
from liteagent.voice.wakeword import OpenWakeWordEngine  # noqa: E402

SAMPLE_RATE = 16000
FRAME_SAMPLES = 1280  # 80 ms @ 16 kHz (openWakeWord native chunk size)


def _pcm_to_wav_bytes(pcm_chunks: list[bytes]) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(b"".join(pcm_chunks))
    return buf.getvalue()


async def _dispatch_command(
    hub_url: str,
    token: str,
    wav_bytes: bytes,
    wake_phrase: str,
    tts_enabled: bool,
    orchestrator: VoiceCommandOrchestrator,
) -> None:
    headers = {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(timeout=60.0) as client:
        stt = await client.post(
            f"{hub_url}/api/v1/voice/transcribe",
            headers=headers,
            files={"file": ("command.wav", wav_bytes, "audio/wav")},
        )
        if stt.status_code == 503:
            print("[voice] Hub STT unavailable (install: uv sync --extra voice).")
            return
        stt.raise_for_status()
        raw_text = str(stt.json().get("text", "")).strip()
        prep = orchestrator.prepare(raw_text, wake_phrase=wake_phrase)
        if not prep.command_text:
            print(f"[voice] Ignored ({prep.reason}): {raw_text!r}")
            return
        print(f"[voice] Command: {prep.command_text}")

        reply_parts: list[str] = []
        ev_name = ""
        async with client.stream(
            "POST",
            f"{hub_url}/api/v1/chat/stream",
            headers={**headers, "Content-Type": "application/json"},
            json={"prompt": prep.command_text},
        ) as resp:
            async for line in resp.aiter_lines():
                s = line.strip()
                if s.startswith("event:"):
                    ev_name = s[6:].strip()
                elif s.startswith("data:"):
                    data = json.loads(s[5:].strip())
                    if ev_name == "token":
                        reply_parts.append(str(data.get("delta", "")))
                    elif ev_name == "approval_required":
                        cue = orchestrator.confirmation_prompt_for_tool(
                            str(data.get("tool_name", "")),
                            int(data.get("risk_tier", 2)),
                        )
                        print(f"[voice] HITL: {cue}")

        reply = "".join(reply_parts).strip()
        print(f"[assistant] {reply}")

        if tts_enabled and reply:
            tts = await client.post(
                f"{hub_url}/api/v1/voice/speak",
                headers=headers,
                json={"text": reply[:2000]},
            )
            if tts.status_code == 200:
                import sounddevice as sd  # type: ignore[import-not-found]

                with wave.open(io.BytesIO(tts.content), "rb") as wf:
                    sr = wf.getframerate()
                    pcm = wf.readframes(wf.getnframes())
                import numpy as np  # type: ignore[import-not-found]

                sd.play(np.frombuffer(pcm, dtype=np.int16), sr)
                sd.wait()


async def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="LiteAgent desktop wake-word listener + native notifications"
    )
    parser.add_argument(
        "--notifications-only",
        action="store_true",
        help="Only run the native desktop notifications SSE bridge (no microphone).",
    )
    parser.add_argument(
        "--no-notifications",
        action="store_true",
        help="Disable the native desktop notification bridge.",
    )
    args = parser.parse_args(argv)

    hub_url = os.environ.get("LITEAGENT_HUB_URL", "http://127.0.0.1:8000").rstrip("/")
    token = os.environ.get("LITEAGENT_API_TOKEN", "").strip()
    if not token:
        print("Error: set LITEAGENT_API_TOKEN in environment before running desktop_wakeword.py.")
        return 1

    notifications_enabled = (
        not args.no_notifications
        and os.environ.get("LITEAGENT_DESKTOP_NOTIFICATIONS", "1").strip().lower()
        not in {"0", "false", "no", "off"}
    )

    if args.notifications_only:
        if not notifications_enabled:
            print("[notifications] Disabled via --no-notifications / env.")
            return 0
        bridge = DesktopNotificationBridge(hub_url=hub_url, token=token)
        bridge.on_alert = lambda p: print(f"[notification] {p.title}: {p.message}")
        print(f"[notifications] Listening on {hub_url}/api/v1/notifications/events ...")
        try:
            await bridge.run_forever()
        except (KeyboardInterrupt, asyncio.CancelledError):
            pass
        return 0

    engine = OpenWakeWordEngine()
    if not engine.package_installed:
        print("openWakeWord is not installed. Run: uv sync --extra voice --extra wakeword")
        return 2
    if not engine.model_exists:
        print(
            "No hey_lite.onnx model found.\n"
            "Place your trained model at data/models/hey_lite.onnx or set "
            "LITEAGENT_WAKEWORD_MODEL_PATH.\n"
            "See docs/VOICE_SETUP.md for full instructions."
        )
        return 3

    import sounddevice as sd  # type: ignore[import-not-found]

    engine.load()
    vad = EnergyVAD(sample_rate=SAMPLE_RATE, silence_timeout_ms=1500)
    orchestrator = VoiceCommandOrchestrator()
    queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=64)
    loop = asyncio.get_running_loop()

    def _audio_cb(indata, frames, time_info, status):  # type: ignore[no-untyped-def]
        if status:
            return
        chunk = bytes(indata)
        try:
            loop.call_soon_threadsafe(queue.put_nowait, chunk)
        except asyncio.QueueFull:
            pass

    print(f"[voice] Listening locally for '{engine.phrase}' (Ctrl+C to stop)...")
    capturing = False
    command_chunks: list[bytes] = []
    bridge_task: asyncio.Task[None] | None = None
    if notifications_enabled:
        bridge = DesktopNotificationBridge(hub_url=hub_url, token=token)
        bridge.on_alert = lambda p: print(f"[notification] {p.title}: {p.message}")
        bridge_task = asyncio.create_task(bridge.run_forever())
        print("[notifications] Native desktop notifications bridge active.")

    try:
        with sd.RawInputStream(
            samplerate=SAMPLE_RATE,
            blocksize=FRAME_SAMPLES,
            dtype="int16",
            channels=1,
            callback=_audio_cb,
        ):
            while True:
                chunk = await queue.get()
                if not capturing:
                    det = engine.process_frame(chunk)
                    if det.detected:
                        print(f"[voice] Wake word detected ({det.score:.2f}) — listening...")
                        capturing = True
                        command_chunks = []
                        vad.reset()
                else:
                    command_chunks.append(chunk)
                    st = vad.process_frame(chunk)
                    if st.utterance_ended:
                        wav_bytes = _pcm_to_wav_bytes(command_chunks)
                        capturing = False
                        command_chunks = []
                        print("[voice] Processing command...")
                        await _dispatch_command(
                            hub_url,
                            token,
                            wav_bytes,
                            engine.phrase,
                            True,
                            orchestrator,
                        )
                        print(f"[voice] Listening locally for '{engine.phrase}'...")
    except KeyboardInterrupt:
        print("\n[voice] Stopping listener and releasing microphone.")
    finally:
        if bridge_task is not None:
            bridge_task.cancel()
            try:
                await bridge_task
            except (asyncio.CancelledError, Exception):
                pass
        engine.unload()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
