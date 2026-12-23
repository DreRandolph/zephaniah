"""Module G: Smart Home & Ambient Kitchen Lighting Sync."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from backend.config.settings import ZephaniahSettings
from backend.core.events import EventBus
from backend.core.memory import MemoryManager
from backend.core.router import ToolRouter, ToolSpec
from backend.core.smart_lights import SUPPORTED_PROVIDERS, SmartLightsController
from backend.modules import BaseModule


class SmartHomeModule(BaseModule):
    """Exposes typed tools for inspecting, discovering, testing, and configuring smart lights."""

    module_name = "smart_home"

    def __init__(
        self,
        settings: ZephaniahSettings,
        memory: MemoryManager,
        events: EventBus,
        router: ToolRouter,
        smart_lights: Optional[SmartLightsController] = None,
    ) -> None:
        super().__init__(settings=settings, memory=memory, events=events, router=router)
        self.smart_lights = smart_lights or SmartLightsController(
            settings=settings, memory=memory, events=events
        )

    def get_tools(self) -> List[ToolSpec]:
        return [
            ToolSpec(
                name="get_kitchen_lights_status",
                module=self.module_name,
                description="Inspect current Kitchen Lights color, brightness, provider, state-to-color mapping, and saved original baseline.",
                parameters={"type": "object", "properties": {}},
                handler=self.get_kitchen_lights_status,
                default_tier=1,
            ),
            ToolSpec(
                name="discover_smart_lights",
                module=self.module_name,
                description="Discover smart bulbs from the configured lighting provider (AiDot, Google Home MCP, Home Assistant, Philips Hue, Govee, LIFX, or Simulator).",
                parameters={"type": "object", "properties": {}},
                handler=self.discover_smart_lights,
                default_tier=1,
            ),
            ToolSpec(
                name="set_kitchen_lights_state",
                module=self.module_name,
                description="Apply a Zephaniah lighting state to Kitchen Lights (`wake_word`, `responding`, `standby`, or `idle` to restore original settings).",
                parameters={
                    "type": "object",
                    "properties": {
                        "phase": {
                            "type": "string",
                            "enum": ["wake_word", "responding", "standby", "idle"],
                            "description": "Lighting phase to trigger (`idle` restores the pre-Zephaniah light settings).",
                        },
                    },
                    "required": ["phase"],
                },
                handler=self.set_kitchen_lights_state,
                default_tier=2,
            ),
            ToolSpec(
                name="configure_kitchen_lights",
                module=self.module_name,
                description="Update Kitchen Lights provider, room name, idle restore timeout, enabled toggle, or scene colors/brightness.",
                parameters={
                    "type": "object",
                    "properties": {
                        "enabled": {"type": "boolean"},
                        "provider": {"type": "string", "enum": list(SUPPORTED_PROVIDERS)},
                        "room_name": {"type": "string"},
                        "idle_timeout_seconds": {"type": "integer"},
                    },
                },
                handler=self.configure_kitchen_lights,
                default_tier=2,
            ),
        ]

    async def get_kitchen_lights_status(self) -> Dict[str, Any]:
        st = self.smart_lights.status()
        cur = st["current"]
        phase = st["active_phase"]
        orig_note = (
            "original settings saved for restore"
            if st["override_active"]
            else "at original baseline"
        )
        return {
            **st,
            "summary": (
                f"{st['room_name']} lights ({st['provider']}): phase={phase}, "
                f"{'ON' if cur['on'] else 'OFF'} {cur['hex']} @ {cur['brightness_pct']}% "
                f"({orig_note}; idle restore {st['idle_timeout_seconds']}s)."
            ),
        }

    async def discover_smart_lights(self) -> Dict[str, Any]:
        return await self.smart_lights.discover_devices()

    async def set_kitchen_lights_state(self, phase: str) -> Dict[str, Any]:
        if phase == "idle":
            return await self.smart_lights.restore_now(reason="tool_restore")
        return await self.smart_lights.sync_for_phase(phase, reason="tool_manual", force=True)

    async def configure_kitchen_lights(
        self,
        enabled: Optional[bool] = None,
        provider: Optional[str] = None,
        room_name: Optional[str] = None,
        idle_timeout_seconds: Optional[int] = None,
    ) -> Dict[str, Any]:
        patch: Dict[str, Any] = {}
        if enabled is not None:
            patch["enabled"] = enabled
        if provider is not None:
            patch["provider"] = provider
        if room_name is not None:
            patch["room_name"] = room_name
        if idle_timeout_seconds is not None:
            patch["idle_timeout_seconds"] = idle_timeout_seconds
        updated = await self.smart_lights.update_config(patch)
        return {
            "status": updated,
            "summary": (
                f"Updated {updated['room_name']} lights config "
                f"(provider={updated['provider']}, enabled={updated['enabled']}, "
                f"idle_timeout={updated['idle_timeout_seconds']}s)."
            ),
        }
