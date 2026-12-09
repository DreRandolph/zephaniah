"""Pluggable Wake Word ("Zephaniah") & Voice Activity Detection (VAD) Barge-In Engine.

Supports four engines selectable via `ZEPHANIAH_WAKEWORD_ENGINE`:
  1. `browser` (Default — Zero Python Audio Dependencies):
       Hands-free continuous wake-word detection & speech recognition inside the
       HUD (Chrome/Edge/Tauri WebView2) via Web Speech API + phonetic matching.
  2. `porcupine` (Recommended Native Desktop — Windows / macOS / Linux):
       Uses `pvporcupine` + `pvrecorder` (prebuilt wheels, no PyAudio or C++
       compiler, ~1% CPU, instant custom "Zephaniah" `.ppn` from Picovoice).
  3. `whisper` (100% Offline, Zero Custom Training):
       Uses `sounddevice` + pure-Python RMS VAD + `faster-whisper` (`tiny.en`)
       with phonetic fuzzy matching for "Zephaniah".
  4. `openwakeword` (Optional Linux ONNX pipeline):
       Uses `openWakeWord` + `PyAudio` + WebRTC VAD if installed.
"""

from __future__ import annotations

import asyncio
import difflib
import logging
import math
import os
import re
import struct
import threading
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

import numpy as np

from backend.config.settings import ZephaniahSettings
from backend.core.events import EventBus
from backend.core.memory import MemoryManager

logger = logging.getLogger("zephaniah.wake_word")

WakeCallback = Callable[[Dict[str, Any]], Awaitable[None]]
BargeInCallback = Callable[[], Awaitable[None]]

# Common ASR phonetic renderings of "Zephaniah" for reliable zero-training matching
PHONETIC_ALIASES = {
    "zephaniah",
    "zefaniah",
    "zephania",
    "sephaniah",
    "sephania",
    "zephanaya",
    "stephania",
    "stephanie",
    "zephyr",
    "zefanya",
    "zeph",
}

WORD_TOKEN_RE = re.compile(r"[a-zA-Z']+")


def matches_wake_phrase(transcript: str, wakeword: str = "zephaniah") -> Tuple[bool, str]:
    """Detect the wake word (or close phonetic match) and return `(matched, trailing_command)`.

    Examples:
        "Zephaniah morning briefing" -> (True, "morning briefing")
        "Hey Zefaniah, check projects" -> (True, "check projects")
        "What is the weather?" -> (False, "")
    """
    cleaned = transcript.strip()
    if not cleaned:
        return False, ""

    target = wakeword.lower().strip()
    aliases = set(PHONETIC_ALIASES)
    aliases.add(target)

    matches = list(WORD_TOKEN_RE.finditer(cleaned))
    for match in matches:
        token = match.group(0).lower().strip("'")
        if token in aliases or (
            len(token) >= 5 and difflib.SequenceMatcher(None, token, target).ratio() >= 0.76
        ):
            trailing = cleaned[match.end() :].lstrip(" ,.:;!?-")
            return True, trailing

    return False, ""


class WakeWordEngine:
    """Manages pluggable wake-word detection and VAD barge-in interruption."""

    SUPPORTED_ENGINES = ("browser", "porcupine", "whisper", "openwakeword")

    def __init__(
        self,
        settings: ZephaniahSettings,
        memory: MemoryManager,
        events: EventBus,
    ) -> None:
        self.settings = settings
        self.memory = memory
        self.events = events
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._on_wake: Optional[WakeCallback] = None
        self._on_barge_in: Optional[BargeInCallback] = None
        self.hardware_active = False
        self.engine = (
            settings.wakeword_engine.lower()
            if settings.wakeword_engine.lower() in self.SUPPORTED_ENGINES
            else "browser"
        )
        self.mode = f"{self.engine}_standby"
        self.last_detection_at: Optional[str] = None
        self.last_score: float = 0.0
        self._availability = self._probe_dependencies()

    def _probe_dependencies(self) -> Dict[str, bool]:
        deps = {
            "pvporcupine": False,
            "pvrecorder": False,
            "faster_whisper": False,
            "sounddevice": False,
            "openwakeword": False,
            "pyaudio": False,
            "webrtcvad": False,
        }
        for mod in list(deps.keys()):
            try:
                __import__(mod)
                deps[mod] = True
            except ImportError:
                deps[mod] = False
        return deps

    def set_callbacks(
        self,
        on_wake: Optional[WakeCallback] = None,
        on_barge_in: Optional[BargeInCallback] = None,
    ) -> None:
        self._on_wake = on_wake
        self._on_barge_in = on_barge_in

    def status(self) -> Dict[str, Any]:
        return {
            "engine": self.engine,
            "supported_engines": list(self.SUPPORTED_ENGINES),
            "wakeword_name": self.settings.wakeword_name,
            "model_path": self.settings.wakeword_model_path,
            "porcupine_keyword_path": self.settings.porcupine_keyword_path,
            "whisper_model": self.settings.whisper_model,
            "threshold": self.settings.wakeword_threshold,
            "audio_enabled_config": self.settings.audio_enabled,
            "hardware_active": self.hardware_active,
            "mode": self.mode,
            "dependencies": self._availability,
            "last_detection_at": self.last_detection_at,
            "last_score": self.last_score,
        }

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()

        # Default engine ("browser") handles wake-word & speech directly inside the HUD
        if self.engine == "browser" or not self.settings.audio_enabled:
            self.mode = "browser_hud_voice" if self.engine == "browser" else "standby_software"
            logger.info("WakeWordEngine ready (engine=%s, mode=%s).", self.engine, self.mode)
            return

        if self.engine == "porcupine":
            if not (self._availability["pvporcupine"] and self._availability["pvrecorder"]):
                logger.warning("Porcupine selected but pvporcupine/pvrecorder not installed; using browser HUD voice.")
                self.mode = "browser_hud_voice"
                return
            if not self.settings.picovoice_access_key:
                logger.warning("Porcupine selected but PICOVOICE_ACCESS_KEY is empty; using browser HUD voice.")
                self.mode = "browser_hud_voice"
                return
            self._start_worker(self._porcupine_loop, "zephaniah-porcupine")
            return

        if self.engine == "whisper":
            if not (self._availability["faster_whisper"] and self._availability["sounddevice"]):
                logger.warning("Whisper selected but faster-whisper/sounddevice not installed; using browser HUD voice.")
                self.mode = "browser_hud_voice"
                return
            self._start_worker(self._whisper_loop, "zephaniah-whisper")
            return

        if self.engine == "openwakeword":
            if not (self._availability["openwakeword"] and self._availability["pyaudio"]):
                logger.warning("openWakeWord selected but dependencies missing; using browser HUD voice.")
                self.mode = "browser_hud_voice"
                return
            self._start_worker(self._openwakeword_loop, "zephaniah-openwakeword")

    def _start_worker(self, target: Callable[[], None], name: str) -> None:
        self._stop_event.clear()
        self._thread = threading.Thread(target=target, name=name, daemon=True)
        self._thread.start()
        self.hardware_active = True
        self.mode = f"{self.engine}_live"
        logger.info("WakeWordEngine hardware listener started (%s).", self.mode)

    async def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self.hardware_active = False

    async def simulate_wake_word(
        self, score: float = 0.96, source: str = "hud", trailing_command: str = ""
    ) -> Dict[str, Any]:
        """Trigger wake-word detection programmatically (from HUD, voice engine, or tests)."""
        now = datetime.now(timezone.utc).isoformat()
        self.last_detection_at = now
        self.last_score = score
        payload = {
            "wakeword": self.settings.wakeword_name,
            "engine": self.engine,
            "score": round(score, 3),
            "source": source,
            "trailing_command": trailing_command,
            "timestamp": now,
        }
        self.memory.working.assistant_state = "listening"
        await self.events.emit("wake_word_detected", payload)
        await self.events.emit("state_change", {"state": "listening"})
        if self._on_wake:
            await self._on_wake(payload)
        return payload

    async def trigger_barge_in(self, source: str = "vad") -> Dict[str, Any]:
        """Interrupt active speech output immediately when user begins speaking."""
        payload = {
            "source": source,
            "previous_state": self.memory.working.assistant_state,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        self.memory.working.assistant_state = "listening"
        await self.events.emit("barge_in", payload)
        await self.events.emit("state_change", {"state": "listening"})
        if self._on_barge_in:
            await self._on_barge_in()
        return payload

    def _emit_audio_and_vad(self, pcm_int16: np.ndarray, speech_counter: List[int]) -> None:
        rms = math.sqrt(float(np.mean(pcm_int16.astype(np.float32) ** 2))) / 32768.0
        if self._loop and self.events.client_count > 0:
            asyncio.run_coroutine_threadsafe(
                self.events.emit("audio_level", {"level": round(min(rms * 4.0, 1.0), 3)}),
                self._loop,
            )
        # Pure-Python RMS Voice Activity Detection (no C++ compiler required on Windows)
        if rms >= self.settings.vad_energy_threshold and self.memory.working.assistant_state == "speaking":
            speech_counter[0] += 1
            if speech_counter[0] >= 3 and self._loop:
                speech_counter[0] = 0
                asyncio.run_coroutine_threadsafe(self.trigger_barge_in("rms_vad"), self._loop)
        else:
            speech_counter[0] = 0

    # ------------------------------------------------------------------
    # Engine 2: Picovoice Porcupine (`pvporcupine` + `pvrecorder`)
    # ------------------------------------------------------------------
    def _porcupine_loop(self) -> None:  # pragma: no cover - requires microphone & AccessKey
        import pvporcupine  # type: ignore
        from pvrecorder import PvRecorder  # type: ignore

        kw_path = self.settings.porcupine_keyword_path
        if os.path.exists(kw_path):
            porcupine = pvporcupine.create(
                access_key=self.settings.picovoice_access_key,
                keyword_paths=[kw_path],
            )
        else:
            # Built-in fallback keyword ("jarvis") until user drops zephaniah_windows.ppn in models/
            logger.info("Custom .ppn not found at %s; using built-in 'jarvis' Porcupine wake word.", kw_path)
            porcupine = pvporcupine.create(
                access_key=self.settings.picovoice_access_key,
                keywords=["jarvis"],
            )

        recorder = PvRecorder(frame_length=porcupine.frame_length, device_index=-1)
        recorder.start()
        speech_counter = [0]
        try:
            while not self._stop_event.is_set():
                frame = recorder.read()
                pcm = np.asarray(frame, dtype=np.int16)
                self._emit_audio_and_vad(pcm, speech_counter)
                keyword_index = porcupine.process(frame)
                if keyword_index >= 0 and self._loop:
                    asyncio.run_coroutine_threadsafe(
                        self.simulate_wake_word(score=0.99, source="porcupine"),
                        self._loop,
                    )
        except Exception as exc:
            logger.error("Porcupine loop terminated: %s", exc)
        finally:
            recorder.stop()
            recorder.delete()
            porcupine.delete()
            self.hardware_active = False
            self.mode = "browser_hud_voice"

    # ------------------------------------------------------------------
    # Engine 3: Offline Faster-Whisper + SoundDevice (Zero Training)
    # ------------------------------------------------------------------
    def _whisper_loop(self) -> None:  # pragma: no cover - requires microphone
        import sounddevice as sd  # type: ignore
        from faster_whisper import WhisperModel  # type: ignore

        model = WhisperModel(self.settings.whisper_model, device="cpu", compute_type="int8")
        sr = self.settings.sample_rate
        block_samples = int(sr * 0.25)  # 250ms chunks
        ring_chunks: List[np.ndarray] = []
        speech_counter = [0]
        voiced_chunks = 0

        try:
            with sd.InputStream(samplerate=sr, channels=1, dtype="int16", blocksize=block_samples) as stream:
                while not self._stop_event.is_set():
                    data, _ = stream.read(block_samples)
                    pcm = data[:, 0]
                    self._emit_audio_and_vad(pcm, speech_counter)
                    rms = math.sqrt(float(np.mean(pcm.astype(np.float32) ** 2))) / 32768.0
                    if rms >= self.settings.vad_energy_threshold:
                        ring_chunks.append(pcm.copy())
                        voiced_chunks += 1
                    elif voiced_chunks >= 2:
                        # End of short utterance — transcribe locally
                        audio_f32 = np.concatenate(ring_chunks).astype(np.float32) / 32768.0
                        ring_chunks.clear()
                        voiced_chunks = 0
                        segments, _ = model.transcribe(audio_f32, language="en", beam_size=1)
                        text = " ".join(seg.text.strip() for seg in segments).strip()
                        matched, trailing = matches_wake_phrase(text, self.settings.wakeword_name)
                        if matched and self._loop:
                            asyncio.run_coroutine_threadsafe(
                                self.simulate_wake_word(
                                    score=0.92, source="faster_whisper", trailing_command=trailing
                                ),
                                self._loop,
                            )
                    else:
                        ring_chunks.clear()
                        voiced_chunks = 0
        except Exception as exc:
            logger.error("Whisper wake-word loop terminated: %s", exc)
        finally:
            self.hardware_active = False
            self.mode = "browser_hud_voice"

    # ------------------------------------------------------------------
    # Engine 4: Legacy openWakeWord (Optional Linux ONNX)
    # ------------------------------------------------------------------
    def _openwakeword_loop(self) -> None:  # pragma: no cover - requires microphone
        import pyaudio  # type: ignore
        from openwakeword.model import Model as OWWModel  # type: ignore

        sample_rate = self.settings.sample_rate
        chunk_samples = 1280
        model_paths = [self.settings.wakeword_model_path] if os.path.exists(self.settings.wakeword_model_path) else []
        oww = OWWModel(wakeword_models=model_paths) if model_paths else OWWModel()
        pa = pyaudio.PyAudio()
        stream = pa.open(
            format=pyaudio.paInt16,
            channels=1,
            rate=sample_rate,
            input=True,
            frames_per_buffer=chunk_samples,
        )
        speech_counter = [0]
        try:
            while not self._stop_event.is_set():
                raw = stream.read(chunk_samples, exception_on_overflow=False)
                pcm = np.frombuffer(raw, dtype=np.int16)
                self._emit_audio_and_vad(pcm, speech_counter)
                prediction = oww.predict(pcm)
                for model_key, score in prediction.items():
                    if float(score) >= self.settings.wakeword_threshold and self._loop:
                        asyncio.run_coroutine_threadsafe(
                            self.simulate_wake_word(score=float(score), source=f"openwakeword:{model_key}"),
                            self._loop,
                        )
                        oww.reset()
                        break
        except Exception as exc:
            logger.error("openWakeWord loop terminated: %s", exc)
        finally:
            stream.stop_stream()
            stream.close()
            pa.terminate()
            self.hardware_active = False
            self.mode = "browser_hud_voice"

    @staticmethod
    def compute_pcm_rms(pcm_bytes: bytes) -> float:
        """Measure normalized RMS amplitude of 16-bit mono PCM audio frames."""
        if not pcm_bytes or len(pcm_bytes) < 2:
            return 0.0
        count = len(pcm_bytes) // 2
        samples = struct.unpack(f"<{count}h", pcm_bytes[: count * 2])
        sq = sum(s * s for s in samples) / max(count, 1)
        return min(math.sqrt(sq) / 32768.0, 1.0)

    @staticmethod
    def is_speech_rms(pcm_bytes: bytes, threshold: float = 0.025) -> bool:
        """Pure-Python RMS Voice Activity Detection without C++ compiler dependencies."""
        return WakeWordEngine.compute_pcm_rms(pcm_bytes) >= threshold
