"""Module E: Hardware, API & Custom Webhooks (Extensible Telemetry & Adapter Bridge)."""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

import httpx

from backend.core.router import ToolSpec
from backend.modules import BaseModule


class IntegrationsModule(BaseModule):
    """Provides a clean pluggable adapter interface for external REST/WS APIs, webhooks & hardware."""

    module_name = "integrations"

    def get_tools(self) -> List[ToolSpec]:
        return [
            ToolSpec(
                name="list_integrations",
                module=self.module_name,
                description="List all registered external REST, WebSocket, webhook, and local hardware adapters.",
                parameters={"type": "object", "properties": {}},
                handler=self.list_integrations,
                default_tier=1,
            ),
            ToolSpec(
                name="register_integration",
                module=self.module_name,
                description="Register a new external REST API, WebSocket feed, webhook, or hardware telemetry endpoint.",
                parameters={
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "description": "Unique adapter name (e.g. home_assistant, ci_monitor)."},
                        "adapter_type": {
                            "type": "string",
                            "enum": ["rest", "websocket", "webhook", "hardware"],
                        },
                        "endpoint_url": {"type": "string", "description": "Base URL or endpoint address."},
                        "health_path": {"type": "string", "description": "Optional relative health check path."},
                        "headers": {"type": "object", "description": "Optional non-secret headers."},
                        "metadata": {"type": "object"},
                    },
                    "required": ["name", "adapter_type", "endpoint_url"],
                },
                handler=self.register_integration,
                default_tier=2,
            ),
            ToolSpec(
                name="poll_integration_status",
                module=self.module_name,
                description="Poll a registered integration endpoint for health status and latency telemetry.",
                parameters={
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "description": "Registered integration name."},
                    },
                    "required": ["name"],
                },
                handler=self.poll_integration_status,
                default_tier=1,
            ),
            ToolSpec(
                name="dispatch_integration_action",
                module=self.module_name,
                description="[Tier 3] Send an outbound mutating POST/PUT/DELETE action to an external API or hardware controller after explicit confirmation.",
                parameters={
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "method": {"type": "string", "enum": ["POST", "PUT", "PATCH", "DELETE"]},
                        "path": {"type": "string"},
                        "payload": {"type": "object"},
                    },
                    "required": ["name"],
                },
                handler=self.dispatch_integration_action,
                default_tier=3,
            ),
        ]

    async def list_integrations(self) -> Dict[str, Any]:
        items = self.memory.list_integrations()
        return {
            "integrations": items,
            "count": len(items),
            "summary": f"{len(items)} external/hardware integration(s) registered.",
        }

    async def register_integration(
        self,
        name: str,
        adapter_type: str,
        endpoint_url: str,
        health_path: str = "",
        headers: Optional[Dict[str, str]] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        record = self.memory.upsert_integration(
            name=name,
            adapter_type=adapter_type,
            endpoint_url=endpoint_url,
            health_path=health_path,
            headers=headers,
            metadata=metadata,
        )
        self.memory.upsert_entity(
            "integration",
            name,
            description=f"{adapter_type.upper()} adapter -> {endpoint_url}",
            attributes={"adapter_type": adapter_type, "endpoint_url": endpoint_url},
        )
        await self.events.emit("memory_updated", {"kind": "integration_registered", "integration": record})
        return {
            "integration": record,
            "summary": f"Registered {adapter_type} integration '{name}' ({endpoint_url}).",
        }

    async def poll_integration_status(self, name: str) -> Dict[str, Any]:
        matches = [i for i in self.memory.list_integrations() if i["name"].lower() == name.lower()]
        if not matches:
            return {"healthy": False, "detail": f"Integration '{name}' not found.", "summary": f"Unknown integration '{name}'."}

        integ = matches[0]
        url = integ["endpoint_url"].rstrip("/")
        if integ["health_path"]:
            url = f"{url}/{integ['health_path'].lstrip('/')}"

        if not url.startswith(("http://", "https://")):
            self.memory.update_integration_status(integ["name"], "configured_non_http")
            return {
                "name": integ["name"],
                "healthy": True,
                "status": "configured_non_http",
                "detail": f"Adapter '{integ['adapter_type']}' registered at {url}.",
                "summary": f"Adapter '{integ['name']}' ({integ['adapter_type']}) registered.",
            }

        started = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=6.0) as client:
                resp = await client.get(url, headers=integ.get("headers") or {})
            latency_ms = round((time.perf_counter() - started) * 1000.0, 1)
            healthy = resp.status_code < 400
            status_label = f"http_{resp.status_code}"
            self.memory.update_integration_status(integ["name"], "healthy" if healthy else status_label)
            return {
                "name": integ["name"],
                "healthy": healthy,
                "status_code": resp.status_code,
                "latency_ms": latency_ms,
                "detail": f"HTTP {resp.status_code} in {latency_ms}ms",
                "summary": f"Integration '{integ['name']}': HTTP {resp.status_code} ({latency_ms}ms).",
            }
        except Exception as exc:
            self.memory.update_integration_status(integ["name"], "unreachable")
            return {
                "name": integ["name"],
                "healthy": False,
                "detail": str(exc),
                "summary": f"Integration '{integ['name']}' unreachable ({exc.__class__.__name__}).",
            }

    async def dispatch_integration_action(
        self,
        name: str,
        method: str = "POST",
        path: str = "",
        payload: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        matches = [i for i in self.memory.list_integrations() if i["name"].lower() == name.lower()]
        if not matches:
            return {"dispatched": False, "summary": f"Integration '{name}' not found."}
        integ = matches[0]
        url = integ["endpoint_url"].rstrip("/")
        if path:
            url = f"{url}/{path.lstrip('/')}"
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.request(
                method.upper(),
                url,
                json=payload or {},
                headers=integ.get("headers") or {},
            )
        return {
            "dispatched": resp.is_success,
            "status_code": resp.status_code,
            "response_preview": resp.text[:500],
            "summary": f"Dispatched {method.upper()} to '{integ['name']}' -> HTTP {resp.status_code}.",
        }
