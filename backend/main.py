"""Zephaniah FastAPI + WebSocket Backend Server.

Exposes:
  - /ws/hud                       Real-time bidirectional WebSocket stream for HUD
  - /api/health                   System telemetry, active mode, memory & daemon health
  - /api/command                  Send text/vision commands to Zephaniah LiveSessionOrchestrator
  - /api/tools                    Inspect registered tools & permission tiers
  - /api/tools/execute            Directly invoke a tool through the 3-tier ToolRouter
  - /api/approvals                List pending Tier 3 approvals
  - /api/approvals/{id}/resolve   Approve or deny a Tier 3 action from HUD or voice
  - /api/memory/*                 Inspect 3-tier memory (working, episodic search, knowledge graph)
  - /api/onboarding/*             First-boot discovery status & controls
  - /api/daemons/*                Inspect & trigger proactive background daemons
  - /api/wakeword/*               Wake-word status, simulated trigger & barge-in endpoints
  - /api/webhooks/{name}          Generic inbound webhook receiver for external triggers
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from backend.config.settings import ZephaniahSettings, get_settings
from backend.core.events import EventBus
from backend.core.live_session import LiveSessionOrchestrator
from backend.core.memory import MemoryManager
from backend.core.router import ToolRouter
from backend.core.scheduler import ProactiveScheduler
from backend.core.smart_lights import GoogleHomeMCPAdapter, SmartLightsController
from backend.core.wake_word import WakeWordEngine
from backend.modules import BaseModule, register_all_modules

logger = logging.getLogger("zephaniah.main")


class CommandRequest(BaseModel):
    text: str = Field(default="", description="User natural language command.")
    source: str = Field(default="hud", description="Origin channel (hud, voice, cli).")
    image_base64: Optional[str] = Field(default=None, description="Optional base64 JPEG/PNG frame.")
    prefer_deep_reasoning: bool = Field(default=False)


class ToolExecuteRequest(BaseModel):
    tool_name: str
    arguments: Dict[str, Any] = Field(default_factory=dict)


class ApprovalResolveRequest(BaseModel):
    approved: bool
    resolved_by: str = Field(default="hud")


class DeepWorkRequest(BaseModel):
    enabled: bool
    label: str = Field(default="Focused Engineering")


class SmartLightsConfigRequest(BaseModel):
    config: Dict[str, Any] = Field(default_factory=dict)


class SmartLightsPreviewRequest(BaseModel):
    phase: str = Field(default="wake_word", description="wake_word | responding | standby | idle")


class ZephaniahRuntime:
    """Holds all wired Zephaniah subsystems for clean lifecycle & test injection."""

    def __init__(self, settings: ZephaniahSettings, db_path: Optional[Path] = None) -> None:
        self.settings = settings
        self.events = EventBus()
        self.memory = MemoryManager(settings=settings, db_path=db_path)
        self.router = ToolRouter(settings=settings, memory=self.memory, events=self.events)
        self.smart_lights = SmartLightsController(
            settings=settings, memory=self.memory, events=self.events
        )
        self.modules: Dict[str, BaseModule] = register_all_modules(
            settings=settings,
            memory=self.memory,
            router=self.router,
            events=self.events,
            smart_lights=self.smart_lights,
        )
        self.live = LiveSessionOrchestrator(
            settings=settings, memory=self.memory, router=self.router, events=self.events
        )
        self.wake_word = WakeWordEngine(settings=settings, memory=self.memory, events=self.events)
        self.scheduler = ProactiveScheduler(
            settings=settings, memory=self.memory, router=self.router, events=self.events
        )

        async def _handle_wake_event(payload: Dict[str, Any]) -> None:
            trailing = str(payload.get("trailing_command") or "").strip()
            if trailing:
                await self.live.handle_user_message(trailing, source="voice")

        # Wire wake trailing-command & VAD barge-in callbacks
        self.wake_word.set_callbacks(
            on_wake=_handle_wake_event,
            on_barge_in=self.live.interrupt_speech,
        )

    async def startup(self) -> None:
        self.smart_lights.start()
        await self.wake_word.start()
        self.scheduler.start()
        logger.info(
            "Zephaniah OS online (%s | %d tools across %d modules).",
            self.live.mode,
            len(self.router.tools),
            len(self.modules),
        )

    async def shutdown(self) -> None:
        self.scheduler.stop()
        await self.live.stop_live_stream()
        await self.wake_word.stop()
        await self.smart_lights.stop()
        for mod in self.modules.values():
            await mod.shutdown()
        self.memory.close()


def create_app(
    settings: Optional[ZephaniahSettings] = None,
    db_path: Optional[Path] = None,
) -> FastAPI:
    cfg = settings or get_settings()
    logging.basicConfig(
        level=getattr(logging, cfg.log_level.upper(), logging.INFO),
        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
    )
    runtime = ZephaniahRuntime(settings=cfg, db_path=db_path)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await runtime.startup()
        try:
            yield
        finally:
            await runtime.shutdown()

    app = FastAPI(
        title="Zephaniah — Personal AI Operating System",
        version="0.1.0",
        description="Proactive, multimodal personal AI operating system with 3-tier memory and strict permission guardrails.",
        lifespan=lifespan,
    )
    app.state.runtime = runtime

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins + ["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ------------------------------------------------------------------
    # Health & Telemetry
    # ------------------------------------------------------------------
    @app.get("/api/health")
    async def get_health() -> Dict[str, Any]:
        ob_state = runtime.memory.get_state("onboarding_state", {"active": False, "completed": False})
        return {
            "status": "online",
            "assistant": "Zephaniah",
            "live_session": runtime.live.status(),
            "wake_word": runtime.wake_word.status(),
            "daemons": runtime.scheduler.status(),
            "memory": {
                **runtime.memory.cloud_backend_status,
                "working_context": runtime.memory.working.snapshot(),
                "entity_counts": runtime.memory.get_knowledge_graph()["counts"],
                "episodic_count": len(runtime.memory.list_recent_episodes(limit=200)),
            },
            "onboarding": ob_state,
            "smart_lights": runtime.smart_lights.status(),
            "tools_registered": len(runtime.router.tools),
            "pending_approvals": runtime.router.list_pending_approvals(),
            "hud_clients": runtime.events.client_count,
        }

    # ------------------------------------------------------------------
    # Conversational Command & Multimodal Live Controls
    # ------------------------------------------------------------------
    @app.post("/api/command")
    async def post_command(req: CommandRequest) -> Dict[str, Any]:
        return await runtime.live.handle_user_message(
            req.text,
            source=req.source,
            image_base64=req.image_base64,
            prefer_deep_reasoning=req.prefer_deep_reasoning,
        )

    @app.post("/api/live/start")
    async def start_live() -> Dict[str, Any]:
        return await runtime.live.start_live_stream()

    @app.post("/api/live/stop")
    async def stop_live() -> Dict[str, Any]:
        return await runtime.live.stop_live_stream()

    @app.post("/api/deep-work")
    async def toggle_deep_work(req: DeepWorkRequest) -> Dict[str, Any]:
        return await runtime.router.execute(
            "set_deep_work_mode",
            {"enabled": req.enabled, "label": req.label},
            actor="hud",
        )

    # ------------------------------------------------------------------
    # Tool Router & Three-Tier Approval Endpoints
    # ------------------------------------------------------------------
    @app.get("/api/tools")
    async def list_tools() -> Dict[str, Any]:
        manifest = runtime.router.list_tools_manifest()
        return {"count": len(manifest), "tools": manifest}

    @app.post("/api/tools/execute")
    async def execute_tool(req: ToolExecuteRequest) -> Dict[str, Any]:
        return await runtime.router.execute(req.tool_name, req.arguments, actor="api")

    @app.get("/api/approvals")
    async def get_approvals() -> Dict[str, Any]:
        pending = runtime.router.list_pending_approvals()
        return {"count": len(pending), "pending": pending}

    @app.post("/api/approvals/{approval_id}/resolve")
    async def resolve_approval(approval_id: str, req: ApprovalResolveRequest) -> Dict[str, Any]:
        result = await runtime.router.resolve_approval(
            approval_id=approval_id, approved=req.approved, resolved_by=req.resolved_by
        )
        if result.get("status") == "not_found":
            raise HTTPException(status_code=404, detail=result["error"])
        return result

    @app.get("/api/audit")
    async def get_audit_logs(limit: int = 30) -> Dict[str, Any]:
        return {"logs": runtime.memory.list_audit_logs(limit=limit)}

    # ------------------------------------------------------------------
    # Three-Tier Memory Inspection Endpoints
    # ------------------------------------------------------------------
    @app.get("/api/memory/overview")
    async def memory_overview() -> Dict[str, Any]:
        return {
            "working": runtime.memory.working.snapshot(),
            "knowledge_graph": runtime.memory.get_knowledge_graph(),
            "recent_episodes": runtime.memory.list_recent_episodes(limit=12),
            "tasks": runtime.memory.list_tasks(),
            "routines": runtime.memory.list_routines(),
            "calendar": runtime.memory.list_calendar_events(limit=10),
            "drafts": runtime.memory.list_drafts(limit=10),
            "integrations": runtime.memory.list_integrations(),
            "onboarding": runtime.memory.get_state("onboarding_state", {"active": False, "completed": False}),
        }

    @app.get("/api/memory/search")
    async def search_memory(q: str, limit: int = 6) -> Dict[str, Any]:
        return await runtime.router.execute("search_memory", {"query": q, "limit": limit}, actor="hud")

    # ------------------------------------------------------------------
    # Daemons & Wake Word Endpoints
    # ------------------------------------------------------------------
    @app.get("/api/daemons")
    async def daemons_status() -> Dict[str, Any]:
        return runtime.scheduler.status()

    @app.post("/api/daemons/{job_id}/run")
    async def run_daemon(job_id: str) -> Dict[str, Any]:
        res = await runtime.scheduler.run_daemon_now(job_id)
        if not res.get("ok"):
            raise HTTPException(status_code=404, detail=res.get("error", "Unknown daemon"))
        return res

    @app.post("/api/wakeword/trigger")
    async def trigger_wakeword() -> Dict[str, Any]:
        return await runtime.wake_word.simulate_wake_word(source="hud_button")

    @app.post("/api/wakeword/barge-in")
    async def trigger_barge_in() -> Dict[str, Any]:
        return await runtime.wake_word.trigger_barge_in(source="hud_button")

    # ------------------------------------------------------------------
    # Smart Lighting & Google Home MCP Endpoints (Module G)
    # ------------------------------------------------------------------
    @app.get("/api/smart-lights/status")
    async def get_smart_lights_status() -> Dict[str, Any]:
        return runtime.smart_lights.status()

    @app.put("/api/smart-lights/config")
    async def put_smart_lights_config(req: SmartLightsConfigRequest) -> Dict[str, Any]:
        updated = await runtime.smart_lights.update_config(req.config)
        return {"ok": True, "status": updated}

    @app.post("/api/smart-lights/discover")
    async def discover_smart_lights() -> Dict[str, Any]:
        return await runtime.smart_lights.discover_devices()

    @app.post("/api/smart-lights/preview")
    async def preview_smart_lights(req: SmartLightsPreviewRequest) -> Dict[str, Any]:
        return await runtime.smart_lights.sync_for_phase(
            req.phase, reason="api_preview", force=True
        )

    @app.post("/api/smart-lights/restore")
    async def restore_smart_lights() -> Dict[str, Any]:
        return await runtime.smart_lights.restore_now(reason="api_restore")

    def _google_home_callback_uri(request: Request) -> str:
        proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "http").split(",")[0].strip()
        host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc).split(",")[0].strip()
        if host and not host.startswith(("127.0.0.1", "localhost")) and proto == "http":
            proto = "https"
        if host:
            return f"{proto}://{host}/api/smart-lights/google-home/callback"
        return str(request.base_url).rstrip("/") + "/api/smart-lights/google-home/callback"

    @app.get("/api/smart-lights/google-home/auth-url")
    async def google_home_auth_url(request: Request) -> Dict[str, Any]:
        cfg_full = runtime.smart_lights.get_config(redacted=False)
        gh = cfg_full.get("google_home_mcp") or {}
        client_id = str(gh.get("client_id") or "").strip()
        if not client_id:
            return {
                "ok": False,
                "error": "Enter and save your Google Cloud OAuth Client ID first.",
            }
        redirect_uri = _google_home_callback_uri(request)
        url = GoogleHomeMCPAdapter.build_oauth_authorize_url(
            client_id=client_id,
            redirect_uri=redirect_uri,
        )
        return {"ok": True, "auth_url": url, "redirect_uri": redirect_uri}

    @app.get("/api/smart-lights/google-home/callback", include_in_schema=False)
    async def google_home_oauth_callback(
        request: Request,
        code: Optional[str] = None,
        error: Optional[str] = None,
    ) -> HTMLResponse:
        if error or not code:
            msg = error or "Missing authorization code."
            return HTMLResponse(
                f"<html><body style='background:#0b0d10;color:#eceff3;font-family:sans-serif;padding:32px;'>"
                f"<h2>Google Home Sign-In Cancelled</h2><p>{msg}</p></body></html>",
                status_code=400,
            )
        cfg_full = runtime.smart_lights.get_config(redacted=False)
        gh = cfg_full.get("google_home_mcp") or {}
        client_id = str(gh.get("client_id") or "").strip()
        client_secret = str(gh.get("client_secret") or "").strip()
        redirect_uri = _google_home_callback_uri(request)
        exchanged = await GoogleHomeMCPAdapter.exchange_oauth_code(
            client_id=client_id,
            client_secret=client_secret,
            code=code,
            redirect_uri=redirect_uri,
        )
        if not exchanged.get("ok"):
            return HTMLResponse(
                f"<html><body style='background:#0b0d10;color:#eceff3;font-family:sans-serif;padding:32px;'>"
                f"<h2>Google Home Token Exchange Failed</h2><p>{exchanged.get('error')}</p></body></html>",
                status_code=400,
            )
        await runtime.smart_lights.save_google_home_tokens(
            access_token=str(exchanged["access_token"]),
            refresh_token=str(exchanged.get("refresh_token") or ""),
            token_expires_at=float(exchanged.get("token_expires_at") or 0),
        )
        return HTMLResponse(
            "<html><body style='background:#0b0d10;color:#eceff3;font-family:sans-serif;padding:32px;'>"
            "<h2 style='color:#10b981;'>Google Home Connected to Zephaniah</h2>"
            "<p>Your OAuth tokens have been stored securely in Zephaniah. You can close this tab and click "
            "<strong>Discover Lights</strong> in Kitchen Lights settings.</p>"
            "<script>setTimeout(() => window.close(), 1800);</script></body></html>"
        )

    # ------------------------------------------------------------------
    # Generic Inbound Webhook Receiver (Module E)
    # ------------------------------------------------------------------
    @app.post("/api/webhooks/{source_name}")
    async def receive_webhook(source_name: str, request: Request) -> Dict[str, Any]:
        try:
            body = await request.json()
        except Exception:
            body = {"raw": (await request.body()).decode("utf-8", errors="ignore")}

        summary = f"Inbound webhook from '{source_name}': {str(body)[:180]}"
        runtime.memory.add_episodic_memory(summary=summary, category="webhook", tags=["webhook", source_name])
        await runtime.events.emit(
            "daemon_alert",
            {
                "daemon": f"webhook:{source_name}",
                "severity": "info",
                "summary": summary,
                "payload": body,
            },
        )
        return {"ok": True, "source": source_name, "received": True}

    def _build_state_snapshot() -> Dict[str, Any]:
        ob_state = runtime.memory.get_state("onboarding_state", {"active": False, "completed": False})
        health_data = {
            "status": "online",
            "assistant": "Zephaniah",
            "live_session": runtime.live.status(),
            "wake_word": runtime.wake_word.status(),
            "daemons": runtime.scheduler.status(),
            "memory": {
                **runtime.memory.cloud_backend_status,
                "working_context": runtime.memory.working.snapshot(),
                "entity_counts": runtime.memory.get_knowledge_graph()["counts"],
                "episodic_count": len(runtime.memory.list_recent_episodes(limit=200)),
            },
            "onboarding": ob_state,
            "smart_lights": runtime.smart_lights.status(),
            "tools_registered": len(runtime.router.tools),
            "pending_approvals": runtime.router.list_pending_approvals(),
            "hud_clients": runtime.events.client_count,
        }
        memory_data = {
            "working": runtime.memory.working.snapshot(),
            "knowledge_graph": runtime.memory.get_knowledge_graph(),
            "recent_episodes": runtime.memory.list_recent_episodes(limit=12),
            "tasks": runtime.memory.list_tasks(),
            "routines": runtime.memory.list_routines(),
            "calendar": runtime.memory.list_calendar_events(limit=10),
            "drafts": runtime.memory.list_drafts(limit=10),
            "integrations": runtime.memory.list_integrations(),
            "onboarding": ob_state,
        }
        return {
            "health": health_data,
            "memory": memory_data,
            "tools": runtime.router.list_tools_manifest(),
        }

    # ------------------------------------------------------------------
    # Bidirectional HUD WebSocket Stream
    # ------------------------------------------------------------------
    @app.websocket("/ws/hud")
    async def hud_websocket(websocket: WebSocket) -> None:
        await runtime.events.connect(websocket)
        await websocket.send_json(
            {
                "id": "snapshot-init",
                "type": "state_snapshot",
                "timestamp": "",
                "payload": _build_state_snapshot(),
            }
        )
        try:
            while True:
                msg = await websocket.receive_json()
                msg_type = msg.get("type", "")
                payload = msg.get("payload", {})

                if msg_type == "command":
                    await runtime.live.handle_user_message(
                        payload.get("text", ""),
                        source=payload.get("source", "hud_ws"),
                        image_base64=payload.get("image_base64"),
                        prefer_deep_reasoning=bool(payload.get("prefer_deep_reasoning", False)),
                    )
                    await runtime.events.emit("state_snapshot", _build_state_snapshot())
                elif msg_type == "approval_decision":
                    await runtime.router.resolve_approval(
                        approval_id=payload.get("approval_id", ""),
                        approved=bool(payload.get("approved", False)),
                        resolved_by="hud_ws",
                    )
                    await runtime.events.emit("state_snapshot", _build_state_snapshot())
                elif msg_type == "run_daemon":
                    await runtime.scheduler.run_daemon_now(str(payload.get("job_id", "")))
                    await runtime.events.emit("state_snapshot", _build_state_snapshot())
                elif msg_type == "deep_work":
                    await runtime.router.execute(
                        "set_deep_work_mode",
                        {
                            "enabled": bool(payload.get("enabled", False)),
                            "label": str(payload.get("label", "")),
                        },
                        actor="hud_ws",
                    )
                    await runtime.events.emit("state_snapshot", _build_state_snapshot())
                elif msg_type == "refresh_state":
                    await websocket.send_json(
                        {
                            "id": "snapshot-refresh",
                            "type": "state_snapshot",
                            "timestamp": "",
                            "payload": _build_state_snapshot(),
                        }
                    )
                elif msg_type == "wake_word":
                    await runtime.wake_word.simulate_wake_word(source="hud_ws")
                elif msg_type == "barge_in":
                    await runtime.wake_word.trigger_barge_in(source="hud_ws")
                elif msg_type == "hud_state":
                    next_state = str(payload.get("state") or "").strip().lower()
                    if next_state in ("idle", "standby", "listening", "reasoning", "speaking", "awaiting_approval"):
                        runtime.memory.working.assistant_state = next_state
                        await runtime.smart_lights.sync_for_phase(
                            next_state, reason=f"hud_ws:{next_state}"
                        )
                elif msg_type == "smart_lights_preview":
                    phase = str(payload.get("phase") or "wake_word")
                    await runtime.smart_lights.sync_for_phase(
                        phase, reason="hud_ws_preview", force=True
                    )
                elif msg_type == "smart_lights_restore":
                    await runtime.smart_lights.restore_now(reason="hud_ws_restore")
                elif msg_type == "audio_chunk" and payload.get("data"):
                    await runtime.live.push_live_audio_chunk(payload["data"])
                elif msg_type == "vision_frame" and payload.get("data"):
                    await runtime.live.push_live_vision_frame(payload["data"])
                elif msg_type == "ping":
                    await websocket.send_json({"type": "pong"})
        except WebSocketDisconnect:
            await runtime.events.disconnect(websocket)
        except Exception as exc:
            logger.debug("WebSocket disconnected with exception: %s", exc)
            await runtime.events.disconnect(websocket)

    # ------------------------------------------------------------------
    # Unified Web Hosting: Serve built React HUD (hud/dist) on `/`
    # ------------------------------------------------------------------
    hud_dist = Path(__file__).resolve().parents[1] / "hud" / "dist"
    if hud_dist.is_dir():
        from fastapi.responses import FileResponse
        from fastapi.staticfiles import StaticFiles

        assets_dir = hud_dist / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="hud-assets")

        @app.get("/", include_in_schema=False)
        async def serve_hud_root() -> FileResponse:
            return FileResponse(str(hud_dist / "index.html"))

        @app.get("/{full_path:path}", include_in_schema=False)
        async def serve_hud_spa(full_path: str) -> FileResponse:
            if full_path.startswith(("api/", "ws/")):
                raise HTTPException(status_code=404, detail="Not found")
            candidate = (hud_dist / full_path).resolve()
            if candidate.is_file() and str(candidate).startswith(str(hud_dist.resolve())):
                return FileResponse(str(candidate))
            return FileResponse(str(hud_dist / "index.html"))

    return app


app = create_app()


if __name__ == "__main__":
    import os
    import uvicorn

    settings = get_settings()
    port = int(os.environ.get("PORT", settings.port))
    host = "0.0.0.0" if os.environ.get("PORT") else settings.host
    uvicorn.run(
        "backend.main:app",
        host=host,
        port=port,
        reload=False,
    )
