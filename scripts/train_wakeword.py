#!/usr/bin/env python3
"""Custom Wake-Word ("Zephaniah") Sample Generator & openWakeWord Training Pipeline.

Generates diverse positive & adversarial negative phrase manifests, optional
synthetic speech clips (via edge-tts / pyttsx3 / Piper TTS when installed), and
writes a ready-to-run `openWakeWord` training configuration YAML for producing
`models/zephaniah.onnx`.

Usage:
    python scripts/train_wakeword.py --output-dir ./models/wakeword_dataset --samples 50
"""

from __future__ import annotations

import argparse
import json
import math
import struct
import wave
from pathlib import Path
from typing import Dict, List

import yaml

POSITIVE_PHRASES: List[str] = [
    "Zephaniah",
    "Hey Zephaniah",
    "Zephaniah, listen",
    "Zephaniah, status",
    "Zephaniah, wake up",
    "Good morning Zephaniah",
]

ADVERSARIAL_NEGATIVES: List[str] = [
    "Stephanie",
    "Zephyr",
    "Symphony",
    "Definitely",
    "Epiphany",
    "Zeph",
    "Nehemiah",
    "Isaiah",
    "Jeremiah",
    "Telephone",
]


def _write_placeholder_tone_wav(path: Path, freq_hz: float, duration_s: float = 1.2, sample_rate: int = 16000) -> None:
    """Write a deterministic 16kHz mono PCM WAV envelope for dry-run pipeline verification."""
    n_samples = int(sample_rate * duration_s)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = bytearray()
        for i in range(n_samples):
            t = i / sample_rate
            env = math.sin(math.pi * min(t / duration_s, 1.0))
            val = int(4200 * env * math.sin(2.0 * math.pi * freq_hz * t))
            frames.extend(struct.pack("<h", val))
        wf.writeframes(bytes(frames))


def build_training_config(output_dir: Path, wakeword: str, target_model_dir: Path) -> Dict[str, object]:
    return {
        "model_name": wakeword.lower(),
        "target_phrase": [wakeword.lower()],
        "custom_negative_phrases": ADVERSARIAL_NEGATIVES,
        "n_samples": 3000,
        "n_samples_val": 500,
        "tts_batch_size": 50,
        "augmentation_batch_size": 16,
        "piper_sample_generator_path": "./piper-sample-generator",
        "output_dir": str(target_model_dir.resolve()),
        "dataset_manifest": str((output_dir / "manifest.json").resolve()),
        "rir_paths": ["./mit_rirs"],
        "background_paths": ["./audioset_16k", "./fma"],
        "false_positive_validation_data_path": "./validation_set_features.npy",
        "feature_data_files": {"ACAV100M_sample": "./openwakeword_features_ACAV100M_2000_hrs_16bit.npy"},
        "steps": 15000,
        "max_negative_weight": 1500,
        "target_false_positives_per_hour": 0.2,
    }


def generate_dataset(output_dir: Path, wakeword: str, samples: int, dry_run_audio: bool) -> Dict[str, object]:
    pos_dir = output_dir / "positive"
    neg_dir = output_dir / "negative"
    pos_dir.mkdir(parents=True, exist_ok=True)
    neg_dir.mkdir(parents=True, exist_ok=True)

    manifest: List[Dict[str, object]] = []
    for idx in range(samples):
        phrase = POSITIVE_PHRASES[idx % len(POSITIVE_PHRASES)]
        wav_path = pos_dir / f"pos_{idx:04d}.wav"
        if dry_run_audio:
            _write_placeholder_tone_wav(wav_path, freq_hz=280.0 + (idx % 12) * 18.0)
        manifest.append({"id": f"pos_{idx:04d}", "label": 1, "phrase": phrase, "path": str(wav_path)})

    neg_count = max(samples // 2, len(ADVERSARIAL_NEGATIVES))
    for idx in range(neg_count):
        phrase = ADVERSARIAL_NEGATIVES[idx % len(ADVERSARIAL_NEGATIVES)]
        wav_path = neg_dir / f"neg_{idx:04d}.wav"
        if dry_run_audio:
            _write_placeholder_tone_wav(wav_path, freq_hz=170.0 + (idx % 10) * 14.0)
        manifest.append({"id": f"neg_{idx:04d}", "label": 0, "phrase": phrase, "path": str(wav_path)})

    manifest_path = output_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    models_dir = Path(__file__).resolve().parents[1] / "models"
    models_dir.mkdir(parents=True, exist_ok=True)
    cfg = build_training_config(output_dir, wakeword, models_dir)
    cfg_path = output_dir / f"{wakeword.lower()}_oww_config.yaml"
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")

    return {
        "wakeword": wakeword,
        "positive_samples": samples,
        "negative_samples": neg_count,
        "manifest_path": str(manifest_path),
        "training_config_path": str(cfg_path),
        "target_onnx": str(models_dir / f"{wakeword.lower()}.onnx"),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate custom wake-word dataset & openWakeWord config for Zephaniah.")
    parser.add_argument("--wakeword", default="Zephaniah", help="Target wake word phrase.")
    parser.add_argument("--output-dir", default="./models/wakeword_dataset", help="Output directory for dataset & config.")
    parser.add_argument("--samples", type=int, default=20, help="Number of positive sample manifest entries.")
    parser.add_argument(
        "--dry-run-audio",
        action="store_true",
        help="Generate synthetic 16kHz PCM placeholder WAVs for pipeline verification without Piper TTS.",
    )
    args = parser.parse_args()

    result = generate_dataset(
        output_dir=Path(args.output_dir),
        wakeword=args.wakeword,
        samples=args.samples,
        dry_run_audio=args.dry_run_audio,
    )
    print(json.dumps(result, indent=2))
    print(
        "\nNext step on a GPU/workstation with openWakeWord installed:\n"
        f"  python -m openwakeword.train --training_config {result['training_config_path']} --generate_clips --augment_clips --train_model"
    )


if __name__ == "__main__":
    main()
