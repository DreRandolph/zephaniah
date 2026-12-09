# Zephaniah — Personal AI Operating System

Zephaniah is a proactive, multimodal personal AI operating system designed as an adaptable blank slate. Rather than starting with hardcoded assumptions, Zephaniah discovers your projects, local workspaces, tools, and daily routines through conversational onboarding, maintains a three-tier memory architecture, executes modular capabilities under strict three-tier permission guardrails, and runs lightweight proactive background daemons.

---

## Architecture Overview

| Layer | Implementation | Location |
|---|---|---|
| **Primary Intelligence & Voice** | Google GenAI SDK (`google-genai`) — Auto-detects best accessible Gemini 4 model (`gemini-4-carbon` / `gemini-4-neon` on Paid tier, `gemini-4-hydrogen` on Free tier) + `gemini-4-live` Multimodal Live API + offline local fallback orchestrator | `backend/core/live_session.py` |
| **Wake Word & Barge-In** | `openWakeWord` (`"Zephaniah"`), `PyAudio`, WebRTC VAD barge-in interruption + software HUD trigger | `backend/core/wake_word.py` |
| **Three-Tier Memory** | Working Context (20-turn ring buffer / optional Redis), Episodic Vector Memory (embeddings + cosine recall), Semantic Knowledge Graph (entities & relations; SQLite default + Supabase `pgvector` / MongoDB adapters) | `backend/core/memory.py` |
| **Three-Tier Guardrails** | Tier 1 (Autonomous Read), Tier 2 (Local Mutation + HUD Notification), Tier 3 (External / Destructive Gate requiring explicit voice or HUD approval) | `backend/core/router.py`, `backend/config/permissions.yaml` |
| **Proactive Daemons** | `APScheduler` — Workspace & Integration Watcher (5m), Schedule & Transit Guard (15m), Daily Debrief & Planner (20:00) | `backend/core/scheduler.py` |
| **Modular Capabilities** | 49 typed tools across Onboarding, System Control, Dev Studio, Productivity, Integrations, and Daily OS | `backend/modules/*.py` |
| **Desktop HUD / Overlay** | Tauri v2 + React + TypeScript + Tailwind CSS with live acoustic orb, action feed & Tier 3 confirmation cards, quick-command bar, and knowledge graph inspector | `hud/` |

---

## Quick Start

### One-Command Launch (Recommended)

**macOS / Linux:**
```bash
chmod +x start.sh
./start.sh            # Launches FastAPI backend (:8420) + Browser HUD (:5173)
# Or launch the native floating Tauri desktop overlay:
./start.sh --tauri
```

**Windows (PowerShell):**
```powershell
.\start.ps1           # Launches FastAPI backend (:8420) + Browser HUD (:5173)
# Or launch the native floating Tauri desktop overlay:
.\start.ps1 -Tauri
```

### Manual Setup

#### 1. Configure Environment
```bash
cp .env.example .env
# Optional: add GEMINI_API_KEY for full Gemini 2.5 Multimodal Live voice & reasoning.
# Zephaniah also runs fully in local deterministic mode out-of-the-box.
```

#### 2. Run the Backend (`FastAPI` + `WebSockets`)
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

uvicorn backend.main:app --host 127.0.0.1 --port 8420 --reload
```

#### 3. Run the Desktop HUD (`React` + `Vite` / `Tauri v2`)
```bash
cd hud
npm install
npm run dev
# Or launch the native floating desktop overlay with Tauri:
# npx @tauri-apps/cli dev
```

### 4. Run Backend Tests
```bash
pytest -v
```

### 5. Hands-Free `"Zephaniah"` Wake Word Options (No `openWakeWord` Required)

Set `ZEPHANIAH_WAKEWORD_ENGINE` in `.env` to choose your wake-word backend:

- **`browser` (Default — Zero Python Installs):** Click the microphone icon in the HUD (Chrome, Edge, or Tauri WebView2) and say `"Zephaniah, morning briefing"` or `"Zephaniah"` followed by a command. Works immediately on Windows/macOS/Linux.
- **`porcupine` (Recommended Native Desktop):** `pip install pvporcupine pvrecorder`, create a free `"Zephaniah"` `.ppn` file at [Picovoice Console](https://console.picovoice.ai/), drop it into `models/zephaniah_windows.ppn`, and set `PICOVOICE_ACCESS_KEY` + `ZEPHANIAH_AUDIO_ENABLED=true`.
- **`whisper` (100% Offline, Zero Model Training):** `pip install faster-whisper sounddevice`, set `ZEPHANIAH_WAKEWORD_ENGINE=whisper` and `ZEPHANIAH_AUDIO_ENABLED=true`. Uses pure-Python RMS VAD (no C++ compiler required).
- **`openwakeword` (Optional Linux ONNX):** Run `python scripts/train_wakeword.py --output-dir ./models/wakeword_dataset --samples 50 --dry-run-audio` if training a custom ONNX model on Linux/Colab.

---

## Three-Tier Permission Model

Permissions are defined declaratively in `backend/config/permissions.yaml` and enforced centrally inside `backend/core/router.py`:

1. **Tier 1 (Autonomous Read / Compute):** Memory recall, git status/diff, calendar agenda, allowlisted read-only diagnostics, screen capture, status polling. Executes immediately.
2. **Tier 2 (Local Mutation with Notification):** Onboarding profile updates, registering projects/milestones/routines, drafting communications, local git staging, watchdog directory registration. Executes and logs visibly to the HUD.
3. **Tier 3 (External / Destructive Actions):** Sending emails/messages, `git commit && push`, deployment webhooks, arbitrary shell commands, file deletion, outbound mutating API calls. Halts prior to execution, emits a Confirmation Card to the HUD, and requires explicit HUD button click or spoken `"confirm"` / `"abort"`. Catastrophic shell patterns (`rm -rf /`, `mkfs.`, etc.) are unconditionally blocked.
