"""Gemini Multimodal Live API Session & Adaptive Reasoning Orchestrator.

Coordinates:
  - Primary Voice & Vision Loop via Google GenAI SDK (`gemini-4-live` Multimodal Live API)
  - Adaptive Gemini 4 chat & deep reasoning auto-selecting the strongest accessible model
    (`gemini-4-carbon` / `gemini-4-neon` on Paid tier, `gemini-4-hydrogen` on Free tier)
  - Strict Tool-Call Routing through `core/router.py` (3-Tier Guardrails)
  - Real-time Barge-In interruption & voice confirmation for Tier 3 gates
  - Zero-Key Local Fallback Orchestrator so Zephaniah runs and executes all
    modules seamlessly before `GEMINI_API_KEY` is configured.
"""

from __future__ import annotations

import asyncio
import base64
import io
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image

from backend.config.settings import ZephaniahSettings
from backend.core.events import EventBus
from backend.core.memory import MemoryManager
from backend.core.router import ToolRouter

logger = logging.getLogger("zephaniah.live_session")

CONFIRM_PHRASES = {"confirm", "approve", "approved", "proceed", "authorize", "yes proceed", "execute"}
DENY_PHRASES = {"deny", "abort", "cancel", "reject", "stop", "no", "decline"}

FAREWELL_PATTERN = re.compile(
    r"^\s*(?:(?:ok(?:ay)?|alright|all\s+right|well|hey|cool|great|awesome|got\s+it|thanks|thank\s+you|zephaniah)[,\s.!]+)*"
    r"(?:"
    r"bye(?:\s+bye)?|"
    r"good\s*bye|"
    r"good\s*night|"
    r"night(?:\s+night)?|"
    r"see\s+ya(?:\s+later)?|"
    r"see\s+you(?:\s+(?:later|soon|tomorrow|around|next\s+time))?|"
    r"catch\s+you\s+later|"
    r"talk\s+to\s+you\s+later|"
    r"speak\s+(?:to|with)\s+you\s+later|"
    r"have\s+a\s+good\s+(?:night|evening|one|day)|"
    r"take\s+care|"
    r"peace\s+out|"
    r"cya|ttyl|"
    r"later(?:\s+zephaniah)?|"
    r"i'?m\s+(?:all\s+)?done|we'?re\s+(?:all\s+)?done|"
    r"that'?s\s+all(?:\s+for\s+now)?|that\s+will\s+be\s+all|"
    r"go\s+to\s+sleep|go\s+idle|stand\s+down|dismiss(?:ed)?"
    r")"
    r"(?:[\s,]+(?:for\s+now|zephaniah|buddy|man|my\s+friend|thanks|thank\s+you))*"
    r"[\s.!?]*$",
    re.IGNORECASE,
)


def is_farewell_utterance(text: str) -> bool:
    """Return True when the user says a farewell/dismissal phrase (e.g. 'bye', 'see you later')."""
    cleaned = (text or "").strip()
    if not cleaned or len(cleaned) > 100:
        return False
    return bool(FAREWELL_PATTERN.match(cleaned))


DEEP_REASONING_HINTS = (
    "architect",
    "code review",
    "debug",
    "design system",
    "plan",
    "refactor",
    "tradeoff",
    "analyze deeply",
    "strategy",
)

PRIMARY_MODEL_LADDER: Tuple[str, ...] = (
    "gemini-4-neon",
    "gemini-4-carbon",
    "gemini-4-hydrogen",
    "gemini-3.8-flash",
    "gemini-3.6-flash",
    "gemini-3.5-flash-lite",
)
REASONING_MODEL_LADDER: Tuple[str, ...] = (
    "gemini-4-carbon",
    "gemini-4-neon",
    "gemini-4-hydrogen",
    "gemini-3.8-flash",
    "gemini-3.1-pro-preview",
    "gemini-3.6-flash",
    "gemini-3.5-flash-lite",
)
LIVE_AUDIO_MODEL_LADDER: Tuple[str, ...] = (
    "gemini-4-live",
    "gemini-3.8-live",
    "gemini-2.5-flash-native-audio-preview-12-2025",
)
DEPRECATED_MODELS = {
    "gemini-2.5-flash",
    "gemini-2.5-pro",
    "gemini-4-argon",
    "gemini-3.5-flash",
    "gemini-2.0-flash",
    "gemini-1.5-pro",
    "gemini-1.5-flash",
}


def _strip_model_prefix(name: str) -> str:
    cleaned = (name or "").strip()
    if cleaned.startswith("models/"):
        return cleaned[len("models/") :]
    return cleaned


def _is_model_access_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(
        token in msg
        for token in (
            "403",
            "404",
            "not found",
            "deprecated",
            "retired",
            "free tier",
            "paid tier",
            "paid api",
            "limit: 0",
            "permission_denied",
            "permission denied",
            "not supported for generatecontent",
            "resource_exhausted",
            "429",
        )
    )


class LiveSessionOrchestrator:
    """Manages Gemini Live API voice/vision streaming and text/tool reasoning turns."""

    def __init__(
        self,
        settings: ZephaniahSettings,
        memory: MemoryManager,
        router: ToolRouter,
        events: EventBus,
    ) -> None:
        self.settings = settings
        self.memory = memory
        self.router = router
        self.events = events
        self._genai_client: Any = None
        self._live_task: Optional[asyncio.Task[Any]] = None
        self._live_active: bool = False
        self._live_input_queue: asyncio.Queue[Dict[str, Any]] = asyncio.Queue()
        self._cancel_speech_event = asyncio.Event()
        self._listed_models: List[str] = []
        self._resolved_live_model: str = self._initial_model(settings.live_model, PRIMARY_MODEL_LADDER)
        self._resolved_reasoning_model: str = self._initial_model(
            settings.reasoning_model, REASONING_MODEL_LADDER
        )
        self._resolved_live_audio_model: str = self._initial_model(
            settings.live_audio_model, LIVE_AUDIO_MODEL_LADDER
        )
        self._init_genai()

    @staticmethod
    def _initial_model(configured: str, ladder: Tuple[str, ...]) -> str:
        clean = _strip_model_prefix(configured)
        if not clean or clean.lower() == "auto" or clean.lower() in DEPRECATED_MODELS:
            return ladder[0]
        return clean

    def _candidate_models(self, use_pro: bool) -> List[str]:
        ladder = REASONING_MODEL_LADDER if use_pro else PRIMARY_MODEL_LADDER
        configured = _strip_model_prefix(
            self.settings.reasoning_model if use_pro else self.settings.live_model
        )
        resolved = self._resolved_reasoning_model if use_pro else self._resolved_live_model

        ordered: List[str] = []
        for m in (configured, resolved, *ladder):
            clean = _strip_model_prefix(m)
            if not clean or clean.lower() == "auto" or clean.lower() in DEPRECATED_MODELS:
                continue
            if clean not in ordered:
                ordered.append(clean)
        return ordered

    def _init_genai(self) -> None:
        if not self.settings.gemini_api_key:
            logger.info("GEMINI_API_KEY not set — Zephaniah running in local deterministic orchestrator mode.")
            return
        try:
            from google import genai  # type: ignore

            self._genai_client = genai.Client(api_key=self.settings.gemini_api_key)
            self._discover_available_models()
            logger.info(
                "Google GenAI client ready (chat=%s, reasoning=%s, live_audio=%s).",
                self._resolved_live_model,
                self._resolved_reasoning_model,
                self._resolved_live_audio_model,
            )
        except Exception as exc:
            logger.warning("Failed to initialize google-genai client: %s", exc)
            self._genai_client = None

    def _discover_available_models(self) -> None:
        """Query the Gemini API model list to align defaults with models exposed to this API key."""
        if self._genai_client is None:
            return
        try:
            listed: List[str] = []
            for item in self._genai_client.models.list():
                name = _strip_model_prefix(getattr(item, "name", "") or "")
                if name.startswith("gemini-"):
                    listed.append(name)
            self._listed_models = listed
            if not listed:
                return
            listed_set = set(listed)

            if self.settings.live_model.strip().lower() in ("", "auto") or self.settings.live_model.strip().lower() in DEPRECATED_MODELS:
                for cand in PRIMARY_MODEL_LADDER:
                    if cand in listed_set:
                        self._resolved_live_model = cand
                        break
            if self.settings.reasoning_model.strip().lower() in ("", "auto") or self.settings.reasoning_model.strip().lower() in DEPRECATED_MODELS:
                for cand in REASONING_MODEL_LADDER:
                    if cand in listed_set:
                        self._resolved_reasoning_model = cand
                        break
            if self.settings.live_audio_model.strip().lower() in ("", "auto") or self.settings.live_audio_model.strip().lower() in DEPRECATED_MODELS:
                for cand in LIVE_AUDIO_MODEL_LADDER:
                    if cand in listed_set:
                        self._resolved_live_audio_model = cand
                        break
        except Exception as exc:
            logger.debug("Skipping startup Gemini model discovery (%s); will resolve on first turn.", exc)

    @property
    def mode(self) -> str:
        return "gemini_live" if self._genai_client is not None else "local_orchestrator"

    def status(self) -> Dict[str, Any]:
        return {
            "mode": self.mode,
            "live_model": self._resolved_live_model,
            "reasoning_model": self._resolved_reasoning_model,
            "live_audio_model": self._resolved_live_audio_model,
            "voice_name": self.settings.voice_name,
            "live_stream_active": self._live_active,
            "assistant_state": self.memory.working.assistant_state,
        }

    def build_system_instruction(self) -> str:
        persona = ""
        user_ctx = ""
        if self.settings.persona_path.exists():
            persona = self.settings.persona_path.read_text(encoding="utf-8")
        if self.settings.user_context_path.exists():
            user_ctx = self.settings.user_context_path.read_text(encoding="utf-8")
        snapshot = self.memory.build_context_snapshot()
        return f"{persona}\n\n---\n\n{user_ctx}\n\n---\n\n{snapshot}"

    async def interrupt_speech(self) -> None:
        """Barge-in handler: cancel any active TTS / live audio emission immediately."""
        self._cancel_speech_event.set()
        self.memory.working.assistant_state = "listening"
        await self.events.emit("state_change", {"state": "listening"})

    # ------------------------------------------------------------------
    # Gemini Multimodal Live API (Bidirectional Audio / Vision Loop)
    # ------------------------------------------------------------------
    async def start_live_stream(self) -> Dict[str, Any]:
        """Connect a persistent Gemini Multimodal Live API WebSocket session."""
        if self._genai_client is None:
            return {
                "ok": False,
                "mode": self.mode,
                "message": "GEMINI_API_KEY is not configured. Using local command & text HUD mode.",
            }
        if self._live_active:
            return {"ok": True, "mode": self.mode, "message": "Multimodal Live session already active."}

        self._live_active = True
        self._live_task = asyncio.create_task(self._run_live_loop(), name="zephaniah-gemini-live")
        return {"ok": True, "mode": self.mode, "message": "Gemini Multimodal Live session started."}

    async def stop_live_stream(self) -> Dict[str, Any]:
        self._live_active = False
        if self._live_task and not self._live_task.done():
            self._live_task.cancel()
            try:
                await self._live_task
            except asyncio.CancelledError:
                pass
        self._live_task = None
        return {"ok": True, "message": "Live session stopped."}

    async def push_live_audio_chunk(self, pcm_base64: str, mime_type: str = "audio/pcm;rate=16000") -> None:
        if self._live_active:
            await self._live_input_queue.put({"kind": "audio", "data": pcm_base64, "mime_type": mime_type})

    async def push_live_vision_frame(self, jpeg_base64: str) -> None:
        if self._live_active:
            await self._live_input_queue.put({"kind": "image", "data": jpeg_base64, "mime_type": "image/jpeg"})

    async def _run_live_loop(self) -> None:  # pragma: no cover - requires live Gemini API key
        from google.genai import types  # type: ignore

        config = types.LiveConnectConfig(
            response_modalities=["AUDIO"],
            system_instruction=types.Content(
                parts=[types.Part.from_text(text=self.build_system_instruction())]
            ),
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(
                        voice_name=self.settings.voice_name
                    )
                )
            ),
            tools=[{"function_declarations": self.router.to_gemini_tool_declarations()}],
        )

        try:
            async with self._genai_client.aio.live.connect(
                model=self._resolved_live_audio_model, config=config
            ) as session:
                await self.events.emit(
                    "live_status",
                    {"connected": True, "model": self._resolved_live_audio_model},
                )

                async def sender() -> None:
                    while self._live_active:
                        item = await self._live_input_queue.get()
                        raw_bytes = base64.b64decode(item["data"])
                        await session.send(
                            input={"data": raw_bytes, "mime_type": item["mime_type"]},
                            end_of_turn=False,
                        )

                async def receiver() -> None:
                    async for message in session.receive():
                        if message.tool_call:
                            responses = []
                            for fn_call in message.tool_call.function_calls:
                                outcome = await self.router.execute(
                                    fn_call.name,
                                    dict(fn_call.args or {}),
                                    actor="gemini_live",
                                )
                                responses.append(
                                    types.FunctionResponse(
                                        id=fn_call.id,
                                        name=fn_call.name,
                                        response=outcome,
                                    )
                                )
                            await session.send(
                                input=types.LiveClientToolResponse(function_responses=responses)
                            )

                        server_content = getattr(message, "server_content", None)
                        if server_content and server_content.model_turn:
                            self.memory.working.assistant_state = "speaking"
                            await self.events.emit("state_change", {"state": "speaking"})
                            for part in server_content.model_turn.parts:
                                if getattr(part, "text", None):
                                    await self.events.emit(
                                        "transcript",
                                        {"role": "assistant", "content": part.text, "source": "live_voice"},
                                    )
                                if getattr(part, "inline_data", None) and part.inline_data.data:
                                    b64_audio = base64.b64encode(part.inline_data.data).decode("ascii")
                                    await self.events.emit(
                                        "audio_output",
                                        {"data": b64_audio, "mime_type": part.inline_data.mime_type},
                                    )

                await asyncio.gather(sender(), receiver())
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            logger.error("Gemini Live loop encountered error: %s", exc)
            await self.events.emit("live_status", {"connected": False, "error": str(exc)})
        finally:
            self._live_active = False

    # ------------------------------------------------------------------
    # Conversational / Command Turn Orchestration (Gemini SDK + Local Fallback)
    # ------------------------------------------------------------------
    async def handle_user_message(
        self,
        text: str,
        *,
        source: str = "hud",
        image_base64: Optional[str] = None,
        prefer_deep_reasoning: bool = False,
    ) -> Dict[str, Any]:
        """Process a user text/voice command, invoke tools via ToolRouter, and emit transcripts."""
        cleaned = text.strip()
        if not cleaned and not image_base64:
            return {"ok": False, "reply": "No command received.", "tool_calls": []}

        self._cancel_speech_event.clear()
        self.memory.record_turn(role="user", content=cleaned or "[Vision frame attached]", source=source)
        await self.events.emit(
            "transcript",
            {"role": "user", "content": cleaned or "[Vision frame attached]", "source": source},
        )

        # 1. Check voice/text confirmation shortcut when a Tier 3 approval is pending
        pending_list = self.router.list_pending_approvals()
        lowered = cleaned.lower().strip(".!? ")
        if pending_list and (lowered in CONFIRM_PHRASES or lowered in DENY_PHRASES):
            approved = lowered in CONFIRM_PHRASES
            resolution = await self.router.resolve_latest_pending(
                approved=approved, resolved_by=source
            )
            if resolution:
                spoken_tool = str(resolution["tool_name"]).replace("_", " ")
                if approved:
                    exec_summary = resolution.get("execution", {}).get("summary") or "all set."
                    reply = (
                        f"Authorization confirmed via {source}, and {spoken_tool} is complete: {exec_summary}"
                    )
                else:
                    reply = f"Authorization declined, so I aborted {spoken_tool} and nothing was sent."
                return await self._finalize_reply(reply, tool_calls=[resolution], model_used="guardrail")

        self.memory.working.assistant_state = "reasoning"
        await self.events.emit("state_change", {"state": "reasoning"})

        end_in_idle = is_farewell_utterance(cleaned)

        # 2. Decide model tier (strongest accessible reasoning model for planning / code review / PRO)
        use_pro = prefer_deep_reasoning or any(h in lowered for h in DEEP_REASONING_HINTS)

        if self._genai_client is not None:
            try:
                return await self._run_gemini_turn(
                    cleaned,
                    image_base64=image_base64,
                    use_pro=use_pro,
                    end_in_idle=end_in_idle,
                )
            except Exception as exc:
                logger.warning("Gemini API call failed (%s); falling back to local orchestrator.", exc)

        # 3. Local Deterministic Orchestrator (works offline / without API key)
        return await self._run_local_orchestrator(
            cleaned, image_base64=image_base64, end_in_idle=end_in_idle
        )

    async def _run_gemini_turn(
        self,
        text: str,
        *,
        image_base64: Optional[str] = None,
        use_pro: bool = False,
        end_in_idle: bool = False,
    ) -> Dict[str, Any]:
        from google.genai import types  # type: ignore

        candidates = self._candidate_models(use_pro)
        contents: List[Any] = []
        # Include recent working context turns for fluid multi-turn conversation
        for turn in list(self.memory.working.recent_turns)[-16:-1]:
            role = "model" if turn["role"] == "assistant" else "user"
            contents.append(types.Content(role=role, parts=[types.Part.from_text(text=turn["content"])]))

        user_parts: List[Any] = []
        if text:
            user_parts.append(types.Part.from_text(text=text))
        if image_base64:
            raw = base64.b64decode(image_base64.split(",")[-1])
            user_parts.append(types.Part.from_bytes(data=raw, mime_type="image/jpeg"))
        contents.append(types.Content(role="user", parts=user_parts))

        # Surface relevant past episodes so conversation feels continuous
        recall_block = ""
        if text:
            recalled = self.memory.search_episodic_memory(query=text, limit=3)
            relevant = [ep for ep in recalled if ep.get("score", 0) >= 0.2]
            if relevant:
                recall_lines = "\n".join(f"- [{ep['category']}] {ep['summary']}" for ep in relevant)
                recall_block = f"\n\n## Relevant Past Conversation & Memory\n{recall_lines}"

        tool_decls = self.router.to_gemini_tool_declarations()
        # Omit deprecated sampling params (temperature/top_p/top_k) for Gemini 4 compatibility
        config = types.GenerateContentConfig(
            system_instruction=self.build_system_instruction() + recall_block,
            tools=[types.Tool(function_declarations=tool_decls)],
        )

        executed_calls: List[Dict[str, Any]] = []
        final_text = ""
        model_name = candidates[0] if candidates else "gemini-4-hydrogen"

        async def _generate_with_fallback(first_hop: bool) -> Any:
            nonlocal model_name
            if not first_hop:
                return await asyncio.to_thread(
                    self._genai_client.models.generate_content,
                    model=model_name,
                    contents=contents,
                    config=config,
                )

            last_exc: Optional[Exception] = None
            for cand in candidates:
                try:
                    resp = await asyncio.to_thread(
                        self._genai_client.models.generate_content,
                        model=cand,
                        contents=contents,
                        config=config,
                    )
                    model_name = cand
                    if use_pro:
                        self._resolved_reasoning_model = cand
                    else:
                        self._resolved_live_model = cand
                    return resp
                except Exception as exc:
                    last_exc = exc
                    if _is_model_access_error(exc):
                        logger.info(
                            "Gemini model %s unavailable on current API key tier (%s); trying next best model.",
                            cand,
                            exc,
                        )
                        continue
                    raise
            if last_exc is not None:
                raise last_exc
            raise RuntimeError("No accessible Gemini model available.")

        # Allow up to 4 sequential function-calling hops
        for hop in range(4):
            response = await _generate_with_fallback(first_hop=(hop == 0))
            fn_calls = getattr(response, "function_calls", None) or []
            if not fn_calls:
                final_text = (response.text or "").strip()
                break

            # Append unmodified model turn (preserves Gemini 4 thought_signature parts)
            if response.candidates:
                contents.append(response.candidates[0].content)

            fn_response_parts = []
            halted_for_tier3 = False
            for fc in fn_calls:
                outcome = await self.router.execute(fc.name, dict(fc.args or {}), actor="gemini")
                executed_calls.append(outcome)
                if outcome.get("status") == "awaiting_approval":
                    halted_for_tier3 = True
                fn_response_parts.append(
                    types.Part.from_function_response(name=fc.name, response=outcome)
                )
            contents.append(types.Content(role="user", parts=fn_response_parts))

            if halted_for_tier3:
                pending = next(c for c in executed_calls if c.get("status") == "awaiting_approval")
                final_text = (
                    f"Action paused at Tier 3 security gate: {pending['risk_summary']} "
                    "Please confirm via the HUD card or say 'confirm' to proceed."
                )
                break

        if not final_text:
            final_text = "Completed the requested operations. Telemetry has been logged to the HUD."

        return await self._finalize_reply(
            final_text,
            tool_calls=executed_calls,
            model_used=model_name,
            end_in_idle=end_in_idle,
        )

    async def _run_local_orchestrator(
        self,
        text: str,
        *,
        image_base64: Optional[str] = None,
        end_in_idle: bool = False,
    ) -> Dict[str, Any]:
        """Intelligent offline intent-to-tool router preserving Zephaniah's persona."""
        lowered = text.lower()
        tool_calls: List[Dict[str, Any]] = []

        # Vision frame attached
        if image_base64:
            vision_info = self.inspect_image_metadata(image_base64)
            self.memory.working.last_screen_summary = vision_info["summary"]
            reply = (
                f"Screen frame captured ({vision_info['width']}×{vision_info['height']} {vision_info['format']}). "
                f"{vision_info['summary']} Configure GEMINI_API_KEY to enable full Gemini Vision semantic analysis."
            )
            return await self._finalize_reply(reply, tool_calls=tool_calls, model_used="local-vision")

        # Active onboarding answer capture (only explicit cancel interrupts the interview)
        ob_state = self.memory.get_state("onboarding_state", {"active": False})
        if ob_state.get("active") and not any(
            k in lowered for k in ("cancel onboarding", "stop onboarding", "exit onboarding")
        ):
            res = await self.router.execute("record_onboarding_answer", {"answer": text}, actor="local_orchestrator")
            tool_calls.append(res)
            data = res.get("result", {})
            reply = data.get("prompt_message") or data.get("summary") or "Profile updated."
            return await self._finalize_reply(reply, tool_calls=tool_calls, model_used="local-orchestrator")

        # Cancel onboarding
        if "cancel onboarding" in lowered or "stop onboarding" in lowered:
            self.memory.set_state("onboarding_state", {"active": False, "completed": ob_state.get("completed", False)})
            return await self._finalize_reply(
                "Onboarding paused. You may resume discovery or register a project whenever convenient.",
                tool_calls=[],
                model_used="local-orchestrator",
            )

        # Start Onboarding Interview
        if any(k in lowered for k in ("onboard", "first boot", "set up my profile", "discover my workflow", "introduce myself")):
            res = await self.router.execute("start_onboarding_interview", {}, actor="local_orchestrator")
            tool_calls.append(res)
            data = res.get("result", {})
            return await self._finalize_reply(
                data.get("prompt_message", "Initiating onboarding."),
                tool_calls=tool_calls,
                model_used="local-orchestrator",
            )

        # Dynamic Project Registration ("Let me tell you about a new project ...")
        proj_match = re.search(
            r"(?:new project|register project|track project)(?:\s+(?:called|named))?\s+([a-zA-Z0-9 _.-]{2,48}?)(?:\s+(?:in|at|under|from)\s+/|$)",
            text,
            re.IGNORECASE,
        )
        if proj_match or "tell you about a new project" in lowered:
            name = proj_match.group(1).strip(" .,:;") if proj_match else "Untitled Project"
            path_match = re.search(r"(/[\w./-]+)", text)
            local_path = path_match.group(1) if path_match else str(self.settings.allowed_workspaces[0])
            res = await self.router.execute(
                "register_project",
                {
                    "name": name,
                    "description": text,
                    "local_path": local_path,
                },
                actor="local_orchestrator",
            )
            tool_calls.append(res)
            data = res.get("result", {})
            return await self._finalize_reply(
                data.get("summary", f"Registered project '{name}'."),
                tool_calls=tool_calls,
                model_used="local-orchestrator",
            )

        # Morning Briefing
        if any(k in lowered for k in ("morning brief", "daily brief", "briefing", "status report")):
            res = await self.router.execute("generate_morning_briefing", {}, actor="local_orchestrator")
            tool_calls.append(res)
            brief = res.get("result", {}).get("briefing_text", "Briefing generated.")
            return await self._finalize_reply(brief, tool_calls=tool_calls, model_used="local-orchestrator")

        # Evening Debrief & Planner
        if any(k in lowered for k in ("debrief", "wrap up", "end of day", "plan tomorrow")):
            res = await self.router.execute("get_daily_debrief", {}, actor="local_orchestrator")
            tool_calls.append(res)
            debrief = res.get("result", {}).get("debrief_text", "Daily debrief prepared.")
            return await self._finalize_reply(debrief, tool_calls=tool_calls, model_used="local-orchestrator")

        # Deep Work Mode toggle
        if "deep work" in lowered or "focus mode" in lowered:
            enable = not any(w in lowered for w in ("off", "disable", "end", "stop", "exit"))
            res = await self.router.execute(
                "set_deep_work_mode",
                {"enabled": enable, "label": "Focused Engineering" if enable else ""},
                actor="local_orchestrator",
            )
            tool_calls.append(res)
            msg = (
                "Deep Work shield engaged. Non-critical daemon notifications are deferred."
                if enable
                else "Deep Work shield disengaged. Full ambient briefings restored."
            )
            return await self._finalize_reply(msg, tool_calls=tool_calls, model_used="local-orchestrator")

        # Tier 3 Guardrail: Send Email / Communication
        if any(k in lowered for k in ("send email", "send message", "email to", "dispatch email")):
            recip_match = re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", text)
            recipient = recip_match.group(0) if recip_match else "team@example.com"
            res = await self.router.execute(
                "send_communication",
                {
                    "channel": "email",
                    "recipient": recipient,
                    "subject": "Zephaniah Dispatched Update",
                    "body": text,
                },
                actor="local_orchestrator",
            )
            tool_calls.append(res)
            reply = (
                f"Tier 3 authorization required before transmitting email to {recipient}. "
                "Confirm via the HUD card or say 'confirm' to proceed."
            )
            return await self._finalize_reply(reply, tool_calls=tool_calls, model_used="local-orchestrator")

        # Tier 3 Guardrail: Push / Deploy / Shell Execution
        if any(k in lowered for k in ("git push", "deploy", "run shell", "execute shell", "delete file")):
            cmd_match = re.search(r"`([^`]+)`", text)
            if "deploy" in lowered:
                res = await self.router.execute(
                    "trigger_deployment_webhook",
                    {"project_name": self.memory.working.active_project or "primary", "environment": "production"},
                    actor="local_orchestrator",
                )
            else:
                command = cmd_match.group(1) if cmd_match else "git status && uptime"
                res = await self.router.execute(
                    "execute_shell_command", {"command": command}, actor="local_orchestrator"
                )
            tool_calls.append(res)
            if res.get("status") == "blocked":
                return await self._finalize_reply(
                    f"Command rejected by hard security guardrail: {res.get('error')}",
                    tool_calls=tool_calls,
                    model_used="local-orchestrator",
                )
            return await self._finalize_reply(
                f"Held at Tier 3 security boundary: {res.get('risk_summary', 'External/destructive command.')} "
                "Confirm via HUD button or say 'confirm'.",
                tool_calls=tool_calls,
                model_used="local-orchestrator",
            )

        # Git Status / Projects inspection
        if any(k in lowered for k in ("git status", "repo", "projects", "check code")):
            proj_res = await self.router.execute("list_projects", {}, actor="local_orchestrator")
            tool_calls.append(proj_res)
            git_res = await self.router.execute("git_status_summary", {}, actor="local_orchestrator")
            tool_calls.append(git_res)
            projects = proj_res.get("result", {}).get("projects", [])
            git_summary = git_res.get("result", {}).get("summary", "No git workspace inspected.")
            reply = (
                f"Tracking {len(projects)} registered project(s). {git_summary}"
                if projects
                else f"No projects are currently registered in the knowledge graph. {git_summary} Say 'start onboarding' or 'register project <name>' to map your workspace."
            )
            return await self._finalize_reply(reply, tool_calls=tool_calls, model_used="local-orchestrator")

        # Add Task
        task_match = re.search(r"(?:add task|create task|remind me to|todo:?)\s+(.+)", text, re.IGNORECASE)
        if task_match:
            title = task_match.group(1).strip()
            res = await self.router.execute(
                "add_task",
                {"title": title, "priority": "high" if "urgent" in lowered else "medium"},
                actor="local_orchestrator",
            )
            tool_calls.append(res)
            return await self._finalize_reply(
                f"Logged task '{title}' to your active queue.",
                tool_calls=tool_calls,
                model_used="local-orchestrator",
            )

        # List Tasks / Calendar
        if any(k in lowered for k in ("tasks", "agenda", "calendar", "schedule", "deadlines")):
            cal_res = await self.router.execute("get_calendar_agenda", {}, actor="local_orchestrator")
            task_res = await self.router.execute("list_tasks", {"status": "pending"}, actor="local_orchestrator")
            tool_calls.extend([cal_res, task_res])
            ev_count = len(cal_res.get("result", {}).get("events", []))
            t_count = len(task_res.get("result", {}).get("tasks", []))
            return await self._finalize_reply(
                f"You have {ev_count} scheduled calendar event(s) and {t_count} pending task(s). Full telemetry is visible in the action feed.",
                tool_calls=tool_calls,
                model_used="local-orchestrator",
            )

        # Memory Search
        if any(k in lowered for k in ("remember", "recall", "search memory", "what do you know")):
            res = await self.router.execute("search_memory", {"query": text}, actor="local_orchestrator")
            tool_calls.append(res)
            hits = res.get("result", {}).get("episodes", [])
            entities = res.get("result", {}).get("matching_entities", [])
            if hits or entities:
                top_ep = hits[0]["summary"] if hits else "No episodic notes matched."
                reply = f"Found {len(hits)} episodic memory record(s) and {len(entities)} knowledge graph entity match(es). Most relevant: {top_ep}"
            else:
                reply = "No matching memories recorded yet. As we work together or complete onboarding, I will index decisions and projects automatically."
            return await self._finalize_reply(reply, tool_calls=tool_calls, model_used="local-orchestrator")

        # Kitchen / Smart Lights Control
        if any(k in lowered for k in ("kitchen light", "smart light", "smart bulb", "google home light", "restore light")):
            if any(k in lowered for k in ("discover", "scan", "find bulb", "find light")):
                res = await self.router.execute("discover_smart_lights", {}, actor="local_orchestrator")
                tool_calls.append(res)
                return await self._finalize_reply(
                    res.get("result", {}).get("summary") or "Completed smart light discovery.",
                    tool_calls=tool_calls,
                    model_used="local-orchestrator",
                )
            if any(k in lowered for k in ("restore", "original", "reset", "idle")):
                res = await self.router.execute(
                    "set_kitchen_lights_state", {"phase": "idle"}, actor="local_orchestrator"
                )
                tool_calls.append(res)
                return await self._finalize_reply(
                    res.get("result", {}).get("summary") or "Restored kitchen lights to their original settings.",
                    tool_calls=tool_calls,
                    model_used="local-orchestrator",
                )
            if any(k in lowered for k in ("blue", "wake")):
                res = await self.router.execute(
                    "set_kitchen_lights_state", {"phase": "wake_word"}, actor="local_orchestrator"
                )
                tool_calls.append(res)
                return await self._finalize_reply(
                    res.get("result", {}).get("summary") or "Set kitchen lights to Wake Word blue at 25%.",
                    tool_calls=tool_calls,
                    model_used="local-orchestrator",
                )
            if any(k in lowered for k in ("teal", "purple", "respond", "speaking")):
                res = await self.router.execute(
                    "set_kitchen_lights_state", {"phase": "responding"}, actor="local_orchestrator"
                )
                tool_calls.append(res)
                return await self._finalize_reply(
                    res.get("result", {}).get("summary") or "Set lights to Responding blue-purple pulse at 45%.",
                    tool_calls=tool_calls,
                    model_used="local-orchestrator",
                )
            if any(k in lowered for k in ("emerald", "green", "standby", "stand by")):
                res = await self.router.execute(
                    "set_kitchen_lights_state", {"phase": "standby"}, actor="local_orchestrator"
                )
                tool_calls.append(res)
                return await self._finalize_reply(
                    res.get("result", {}).get("summary") or "Set lights to Standby emerald green at 25%.",
                    tool_calls=tool_calls,
                    model_used="local-orchestrator",
                )
            res = await self.router.execute("get_kitchen_lights_status", {}, actor="local_orchestrator")
            tool_calls.append(res)
            return await self._finalize_reply(
                res.get("result", {}).get("summary") or "Smart lights sync is active.",
                tool_calls=tool_calls,
                model_used="local-orchestrator",
            )

        # Diagnostics
        if any(k in lowered for k in ("diagnostic", "system health", "disk", "uptime")):
            res = await self.router.execute("run_safe_diagnostic", {"command": "uptime"}, actor="local_orchestrator")
            tool_calls.append(res)
            output = res.get("result", {}).get("stdout", "").strip()
            return await self._finalize_reply(
                f"Local system diagnostic nominal: {output or 'completed.'}",
                tool_calls=tool_calls,
                model_used="local-orchestrator",
            )

        # Natural conversation handling (greetings, farewells, check-ins, banter, venting, questions)
        reply = self._compose_conversational_reply(text, lowered)
        self.memory.add_episodic_memory(
            summary=f"Conversation with user: {text[:240]}", category="conversation"
        )
        return await self._finalize_reply(
            reply,
            tool_calls=tool_calls,
            model_used="local-orchestrator",
            end_in_idle=end_in_idle,
        )

    def _compose_conversational_reply(self, text: str, lowered: str) -> str:
        """Warm, Jarvis-inspired conversational fallback when GEMINI_API_KEY is not configured."""
        profile = self.memory.get_entity_by_name("user_profile", "Primary User")
        user_name = ""
        if profile and profile.get("description"):
            first_token = profile["description"].split(",")[0].strip().split()[0]
            if first_token.isalpha() and len(first_token) <= 20:
                user_name = first_token
        addr = f", {user_name}" if user_name else ""

        if is_farewell_utterance(text):
            if "night" in lowered:
                return f"Goodnight{addr}. Standing down—just call my name whenever you need me."
            return f"See you later{addr}. Standing down until you call me."

        if re.search(r"\b(hi|hello|hey|good morning|good afternoon|good evening|yo|sup|what's up|whats up)\b", lowered):
            return (
                f"Hey{addr}—good to hear from you. How's your day treating you so far? "
                "We can just talk, kick around an idea, or dive into your projects whenever you feel like it."
            )

        if any(k in lowered for k in ("how are you", "how's it going", "how are things", "how do you feel")):
            return (
                f"Running smoothly and in good spirits{addr}. Quiet on my end—just keeping an eye on things "
                "and happy to chat. What's on your mind right now?"
            )

        if any(k in lowered for k in ("who are you", "what are you", "tell me about yourself", "your name")):
            return (
                "I'm Zephaniah—part personal operating system, part sounding board. "
                "I'm here to help keep your projects and day organized, sure, but I'm just as happy to have a real "
                "conversation, brainstorm, or talk through whatever's on your mind."
            )

        if any(k in lowered for k in ("thank", "thanks", "appreciate it", "cheers")):
            return f"Anytime{addr}. Always glad to help—just let me know what you want to get into next."

        if any(k in lowered for k in ("joke", "make me laugh", "funny")):
            return (
                "Here's a classic: There are only two hard things in computer science—cache invalidation, "
                "naming things, and off-by-one errors. Tough crowd, or do you want another one?"
            )

        if any(k in lowered for k in ("tired", "exhausted", "stressed", "overwhelmed", "rough day", "long day", "burnt out")):
            return (
                f"Sounds like you've been carrying a lot today{addr}. We don't have to touch a single task list right now—"
                "want to vent about what's been draining you, or take a breather and talk about something completely unrelated?"
            )

        if any(k in lowered for k in ("bored", "nothing to do", "just chatting", "want to talk", "chat with me")):
            return (
                "I'm all ears. What are you in the mood to talk about—tech, something you're thinking of building, "
                "music, movies, or just unpacking whatever's been bouncing around in your head today?"
            )

        if "?" in text:
            recalled = self.memory.search_episodic_memory(query=text, limit=1)
            if recalled and recalled[0].get("score", 0) >= 0.35:
                return (
                    f"Good question{addr}. From what we've talked about earlier, this connects to: "
                    f"\"{recalled[0]['summary']}\". Tell me a bit more about what angle you're thinking of—and once "
                    "you add your GEMINI_API_KEY in `.env`, I'll be able to riff with you at full Gemini 2.5 depth."
                )
            return (
                f"That's an interesting question{addr}. Right now I'm running in offline local mode (without a Gemini API key), "
                "so my open-ended reasoning is lightweight—but drop your `GEMINI_API_KEY` into `.env` and we can have "
                "full, unrestricted back-and-forth conversations on literally any topic. In the meantime, tell me your take on it."
            )

        projects = self.memory.list_entities("project")
        if projects:
            return (
                f"I hear you{addr}—I'll keep that in mind. Want to unpack that a bit more, or pivot into "
                f"{projects[0]['name']}? (Tip: add `GEMINI_API_KEY` in `.env` whenever you want full open-ended Gemini 2.5 conversation.)"
            )
        return (
            f"Got it{addr}—I'm listening, and I've noted that down. Feel free to keep talking through it, "
            "or drop `GEMINI_API_KEY` into `.env` to unlock full, natural Gemini 2.5 voice and open-ended conversation."
        )

    async def _finalize_reply(
        self,
        reply: str,
        *,
        tool_calls: List[Dict[str, Any]],
        model_used: str,
        end_in_idle: bool = False,
    ) -> Dict[str, Any]:
        # Adapt conciseness in Deep Work mode
        if self.memory.working.deep_work_mode and len(reply) > 260:
            first_sentences = ". ".join(reply.split(". ")[:2]).strip()
            if not first_sentences.endswith("."):
                first_sentences += "."
            reply = f"[Deep Work] {first_sentences}"

        self.memory.record_turn(
            role="assistant",
            content=reply,
            source=model_used,
            metadata={"tool_count": len(tool_calls), "farewell": end_in_idle},
        )
        if self.memory.working.assistant_state != "awaiting_approval":
            self.memory.working.assistant_state = "speaking"
            await self.events.emit("state_change", {"state": "speaking"})

        await self.events.emit(
            "transcript",
            {
                "role": "assistant",
                "content": reply,
                "source": model_used,
                "tool_count": len(tool_calls),
                "farewell": end_in_idle,
            },
        )

        if self.memory.working.assistant_state != "awaiting_approval":
            final_state = "idle" if end_in_idle else "standby"
            self.memory.working.assistant_state = final_state
            payload: Dict[str, Any] = {"state": final_state}
            if end_in_idle:
                payload["reason"] = "user_farewell"
            await self.events.emit("state_change", payload)

        return {
            "ok": True,
            "reply": reply,
            "model_used": model_used,
            "tool_calls": tool_calls,
            "farewell": end_in_idle,
            "pending_approvals": self.router.list_pending_approvals(),
        }

    @staticmethod
    def inspect_image_metadata(image_base64: str) -> Dict[str, Any]:
        raw = base64.b64decode(image_base64.split(",")[-1])
        img = Image.open(io.BytesIO(raw))
        width, height = img.size
        fmt = img.format or "PNG"
        return {
            "width": width,
            "height": height,
            "format": fmt,
            "mode": img.mode,
            "summary": f"Visual buffer ingested ({width}x{height} {fmt}, mode={img.mode}).",
        }
