"""Tests for pluggable WakeWordEngine, phonetic matching, and pure-Python RMS VAD."""

import struct
from pathlib import Path

import pytest

from backend.config.settings import ZephaniahSettings
from backend.core.events import EventBus
from backend.core.memory import MemoryManager
from backend.core.wake_word import WakeWordEngine, matches_wake_phrase


def test_phonetic_wake_phrase_matching_and_trailing_command() -> None:
    matched, trailing = matches_wake_phrase("Zephaniah, give me my morning briefing")
    assert matched is True
    assert trailing == "give me my morning briefing"

    # Common ASR phonetic variants of "Zephaniah"
    matched2, trailing2 = matches_wake_phrase("Hey Zefaniah check projects")
    assert matched2 is True
    assert trailing2 == "check projects"

    matched3, trailing3 = matches_wake_phrase("Stephania")
    assert matched3 is True
    assert trailing3 == ""

    matched4, trailing4 = matches_wake_phrase("Schedule a meeting for tomorrow at noon")
    assert matched4 is False
    assert trailing4 == ""


def test_pure_python_rms_vad() -> None:
    silent_pcm = struct.pack("<160h", *([0] * 160))
    loud_pcm = struct.pack("<160h", *([6000] * 160))

    assert WakeWordEngine.is_speech_rms(silent_pcm, threshold=0.025) is False
    assert WakeWordEngine.is_speech_rms(loud_pcm, threshold=0.025) is True


@pytest.mark.asyncio
async def test_pluggable_wake_word_engine_default_and_fallback(tmp_path: Path) -> None:
    settings = ZephaniahSettings(
        sqlite_path=str(tmp_path / "ww.db"),
        wakeword_engine="porcupine",
        audio_enabled=True,
        picovoice_access_key="",
    )
    mem = MemoryManager(settings=settings, db_path=tmp_path / "ww.db")
    events = EventBus()
    engine = WakeWordEngine(settings=settings, memory=mem, events=events)
    try:
        await engine.start()
        status = engine.status()
        assert status["engine"] == "porcupine"
        # Gracefully degrades to browser HUD voice when Picovoice key/deps aren't installed
        assert status["mode"] == "browser_hud_voice"

        res = await engine.simulate_wake_word(source="test", trailing_command="morning briefing")
        assert res["trailing_command"] == "morning briefing"
    finally:
        await engine.stop()
        mem.close()
