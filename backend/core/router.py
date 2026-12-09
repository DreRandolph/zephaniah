"""Gemini Function-Calling Router & Three-Tier Security Permission Guardrails.

Enforces strict execution tiers defined in backend/config/permissions.yaml:
  - Tier 1 (Autonomous Read/Compute): executes immediately.
  - Tier 2 (Local Mutation with Notification): executes and pushes HUD notification.
  - Tier 3 (External / Destructive Actions): halts before side effects, creates a
    PendingApproval token, emits a confirmation card to the HUD, and requires explicit
    voice or HUD approval before executing.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

import yaml

from backend.config.settings import ZephaniahSettings
from backend.core.events import EventBus
from backend.core.memory import MemoryManager

logger = logging.getLogger("zephaniah.router")

ToolHandler = Callable[..., Any]


@dataclass
class ToolSpec:
    """Typed declaration for a modular Zephaniah tool exposed to Gemini."""

    name: str
    module: str
    description: str
    parameters: Dict[str, Any]
    handler: ToolHandler
    default_tier: Optional[int] = None


@dataclass
class PendingApproval:
    """Frozen Tier 3 tool invocation awaiting explicit voice or HUD confirmation."""

    approval_id: str
    tool_name: str
    module: str
    tier: int
    arguments: Dict[str, Any]
    risk_summary: str
    created_at: str
    expires_at: str
    status: str = "pending"  # pending | approved | denied | expired
    resolved_by: Optional[str] = None
    result: Optional[Dict[str, Any]] = None
    event: asyncio.Event = field(default_factory=asyncio.Event, repr=False)

    def to_public_dict(self) -> Dict[str, Any]:
        return {
            "approval_id": self.approval_id,
            "tool_name": self.tool_name,
            "module": self.module,
            "tier": self.tier,
            "arguments": self.arguments,
            "risk_summary": self.risk_summary,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "status": self.status,
            "resolved_by": self.resolved_by,
        }


class ToolRouter:
    """Central registry, Gemini schema builder, and 3-tier permission enforcer."""

    def __init__(
        self,
        settings: ZephaniahSettings,
        memory: MemoryManager,
        events: EventBus,
        permissions_path: Optional[Path] = None,
    ) -> None:
        self.settings = settings
        self.memory = memory
        self.events = events
        self.permissions_path = permissions_path or settings.permissions_path
        self._tools: Dict[str, ToolSpec] = {}
        self._pending: Dict[str, PendingApproval] = {}
        self._tier_map: Dict[str, int] = {}
        self._default_tier: int = 3
        self._blocked_patterns: List[re.Pattern[str]] = []
        self._escalate_patterns: List[re.Pattern[str]] = []
        self._allowed_diag_cmds: List[str] = []
        self.raw_permissions: Dict[str, Any] = {}
        self.reload_permissions()

    def reload_permissions(self) -> None:
        with open(self.permissions_path, "r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}
        self.raw_permissions = data
        self._default_tier = int(data.get("default_tier", 3))
        self._tier_map = {}

        tiers = data.get("tiers", {})
        for tier_num, key in ((1, "tier_1"), (2, "tier_2"), (3, "tier_3")):
            for tool_name in tiers.get(key, {}).get("tools", []):
                self._tier_map[tool_name] = tier_num

        shell_rules = data.get("shell_guardrails", {})
        self._allowed_diag_cmds = list(shell_rules.get("allowed_diagnostic_commands", []))
        self._blocked_patterns = [
            re.compile(pat, re.IGNORECASE) for pat in shell_rules.get("blocked_patterns", [])
        ]
        self._escalate_patterns = [
            re.compile(pat, re.IGNORECASE)
            for pat in shell_rules.get("escalate_to_tier_3_patterns", [])
        ]

    def register(self, spec: ToolSpec) -> None:
        self._tools[spec.name] = spec

    def register_many(self, specs: List[ToolSpec]) -> None:
        for spec in specs:
            self.register(spec)

    @property
    def tools(self) -> Dict[str, ToolSpec]:
        return dict(self._tools)

    @property
    def allowed_diagnostic_commands(self) -> List[str]:
        return list(self._allowed_diag_cmds)

    def get_tool_tier(self, tool_name: str, arguments: Optional[Dict[str, Any]] = None) -> Tuple[int, Optional[str]]:
        """Classify a tool call into Tier 1 / 2 / 3 with dynamic argument-level guardrails.

        Returns `(tier, block_reason)`. If `block_reason` is non-None, execution is
        hard-blocked regardless of confirmation.
        """
        args = arguments or {}
        # Check hard-blocked catastrophic patterns across any command/shell parameter
        command_text = " ".join(
            str(v)
            for k, v in args.items()
            if k in {"command", "cmd", "shell_command", "args", "path"} and v is not None
        )
        if command_text:
            for pat in self._blocked_patterns:
                if pat.search(command_text):
                    return 3, f"Blocked catastrophic command pattern matching '{pat.pattern}'"

        base_tier = self._tier_map.get(tool_name)
        if base_tier is None:
            spec = self._tools.get(tool_name)
            base_tier = spec.default_tier if (spec and spec.default_tier is not None) else self._default_tier

        # Dynamic escalation if shell arguments contain destructive or external-mutation verbs
        if command_text and base_tier < 3:
            for pat in self._escalate_patterns:
                if pat.search(command_text):
                    return 3, None

        return base_tier, None

    def list_tools_manifest(self) -> List[Dict[str, Any]]:
        manifest: List[Dict[str, Any]] = []
        for name, spec in sorted(self._tools.items()):
            tier, _ = self.get_tool_tier(name)
            manifest.append(
                {
                    "name": spec.name,
                    "module": spec.module,
                    "tier": tier,
                    "description": spec.description,
                    "parameters": spec.parameters,
                }
            )
        return manifest

    def to_gemini_tool_declarations(self) -> List[Dict[str, Any]]:
        """Return Gemini-compatible function declarations for Live API and generate_content."""
        declarations: List[Dict[str, Any]] = []
        for spec in self._tools.values():
            tier, _ = self.get_tool_tier(spec.name)
            declarations.append(
                {
                    "name": spec.name,
                    "description": f"[Tier {tier} | {spec.module}] {spec.description}",
                    "parameters": spec.parameters,
                }
            )
        return declarations

    def list_pending_approvals(self) -> List[Dict[str, Any]]:
        self._expire_stale_approvals()
        return [p.to_public_dict() for p in self._pending.values() if p.status == "pending"]

    def _expire_stale_approvals(self) -> None:
        now = datetime.now(timezone.utc)
        for pending in list(self._pending.values()):
            if pending.status == "pending":
                exp = datetime.fromisoformat(pending.expires_at)
                if now > exp:
                    pending.status = "expired"
                    pending.event.set()

    async def execute(
        self,
        tool_name: str,
        arguments: Optional[Dict[str, Any]] = None,
        *,
        actor: str = "zephaniah",
        wait_for_approval: bool = False,
    ) -> Dict[str, Any]:
        """Execute a tool call through the Three-Tier Security & Permission Guardrails."""
        args = dict(arguments or {})
        spec = self._tools.get(tool_name)
        if not spec:
            return {
                "ok": False,
                "status": "unknown_tool",
                "error": f"Tool '{tool_name}' is not registered.",
            }

        tier, block_reason = self.get_tool_tier(tool_name, args)
        if block_reason:
            self.memory.record_audit_log(
                tool_name=tool_name,
                tier=3,
                status="blocked",
                arguments=args,
                result_summary=block_reason,
                actor=actor,
            )
            await self.events.emit(
                "tool_blocked",
                {
                    "tool_name": tool_name,
                    "module": spec.module,
                    "tier": 3,
                    "arguments": args,
                    "reason": block_reason,
                },
            )
            return {
                "ok": False,
                "status": "blocked",
                "tier": 3,
                "error": block_reason,
            }

        # Tier 3 Guardrail: halt before side effects and require explicit voice/HUD confirmation
        if tier >= 3:
            approval_id = str(uuid.uuid4())
            now = datetime.now(timezone.utc)
            expires = now + timedelta(seconds=self.settings.approval_timeout_seconds)
            risk_summary = self._describe_tier3_risk(spec, args)
            pending = PendingApproval(
                approval_id=approval_id,
                tool_name=tool_name,
                module=spec.module,
                tier=3,
                arguments=args,
                risk_summary=risk_summary,
                created_at=now.isoformat(),
                expires_at=expires.isoformat(),
            )
            self._pending[approval_id] = pending

            self.memory.record_audit_log(
                tool_name=tool_name,
                tier=3,
                status="awaiting_approval",
                arguments=args,
                result_summary=risk_summary,
                actor=actor,
            )
            self.memory.working.assistant_state = "awaiting_approval"
            await self.events.emit("state_change", {"state": "awaiting_approval"})
            await self.events.emit("approval_required", pending.to_public_dict())

            if not wait_for_approval:
                return {
                    "ok": False,
                    "status": "awaiting_approval",
                    "tier": 3,
                    "approval_id": approval_id,
                    "risk_summary": risk_summary,
                    "message": (
                        f"Tier 3 authorization required for '{tool_name}'. "
                        "Awaiting explicit voice or HUD confirmation."
                    ),
                }

            try:
                await asyncio.wait_for(
                    pending.event.wait(), timeout=float(self.settings.approval_timeout_seconds)
                )
            except asyncio.TimeoutError:
                pending.status = "expired"
                await self.events.emit("approval_resolved", pending.to_public_dict())
                return {
                    "ok": False,
                    "status": "approval_expired",
                    "tier": 3,
                    "approval_id": approval_id,
                    "error": "Confirmation window elapsed without authorization.",
                }

            if pending.status == "approved" and pending.result is not None:
                return pending.result
            return {
                "ok": False,
                "status": pending.status,
                "tier": 3,
                "approval_id": approval_id,
                "message": f"Action '{tool_name}' was {pending.status}.",
            }

        # Tier 1 & Tier 2: Execute immediately (Tier 2 notifies HUD prominently)
        return await self._invoke_handler(spec, tier=tier, args=args, actor=actor)

    async def resolve_approval(
        self,
        approval_id: str,
        approved: bool,
        resolved_by: str = "hud",
    ) -> Dict[str, Any]:
        """Approve or deny a pending Tier 3 action (from HUD button or voice command)."""
        self._expire_stale_approvals()
        pending = self._pending.get(approval_id)
        if not pending:
            return {"ok": False, "status": "not_found", "error": f"Approval '{approval_id}' not found."}
        if pending.status != "pending":
            return {
                "ok": False,
                "status": pending.status,
                "error": f"Approval '{approval_id}' is already {pending.status}.",
            }

        pending.resolved_by = resolved_by
        if not approved:
            pending.status = "denied"
            self.memory.record_audit_log(
                tool_name=pending.tool_name,
                tier=3,
                status="denied",
                arguments=pending.arguments,
                result_summary=f"Denied by {resolved_by}",
                actor=resolved_by,
            )
            self.memory.working.assistant_state = "standby"
            await self.events.emit("approval_resolved", pending.to_public_dict())
            await self.events.emit("state_change", {"state": "standby"})
            pending.event.set()
            return {
                "ok": True,
                "status": "denied",
                "approval_id": approval_id,
                "tool_name": pending.tool_name,
            }

        pending.status = "approved"
        spec = self._tools[pending.tool_name]
        exec_result = await self._invoke_handler(
            spec, tier=3, args=pending.arguments, actor=f"approved:{resolved_by}"
        )
        pending.result = exec_result
        self.memory.working.assistant_state = "standby"
        await self.events.emit(
            "approval_resolved",
            {**pending.to_public_dict(), "execution": exec_result},
        )
        await self.events.emit("state_change", {"state": "standby"})
        pending.event.set()
        return {
            "ok": exec_result.get("ok", False),
            "status": "approved_and_executed",
            "approval_id": approval_id,
            "tool_name": pending.tool_name,
            "execution": exec_result,
        }

    async def resolve_latest_pending(
        self, approved: bool, resolved_by: str = "voice"
    ) -> Optional[Dict[str, Any]]:
        """Voice shortcut: resolve the most recent pending Tier 3 approval."""
        pending_items = [p for p in self._pending.values() if p.status == "pending"]
        if not pending_items:
            return None
        latest = sorted(pending_items, key=lambda p: p.created_at)[-1]
        return await self.resolve_approval(latest.approval_id, approved=approved, resolved_by=resolved_by)

    async def _invoke_handler(
        self,
        spec: ToolSpec,
        *,
        tier: int,
        args: Dict[str, Any],
        actor: str,
    ) -> Dict[str, Any]:
        call_id = str(uuid.uuid4())
        await self.events.emit(
            "tool_started",
            {
                "call_id": call_id,
                "tool_name": spec.name,
                "module": spec.module,
                "tier": tier,
                "arguments": args,
            },
        )
        try:
            raw = spec.handler(**args)
            if inspect.isawaitable(raw):
                result_data = await raw
            else:
                result_data = raw
            summary = self._summarize_result(result_data)
            self.memory.record_audit_log(
                tool_name=spec.name,
                tier=tier,
                status="completed",
                arguments=args,
                result_summary=summary,
                actor=actor,
            )
            payload = {
                "call_id": call_id,
                "ok": True,
                "status": "completed",
                "tool_name": spec.name,
                "module": spec.module,
                "tier": tier,
                "notify_hud": tier >= 2,
                "arguments": args,
                "result": result_data,
                "summary": summary,
            }
            await self.events.emit("tool_completed", payload)
            return payload
        except Exception as exc:
            logger.exception("Tool '%s' raised an error", spec.name)
            self.memory.record_audit_log(
                tool_name=spec.name,
                tier=tier,
                status="error",
                arguments=args,
                result_summary=str(exc),
                actor=actor,
            )
            error_payload = {
                "call_id": call_id,
                "ok": False,
                "status": "error",
                "tool_name": spec.name,
                "module": spec.module,
                "tier": tier,
                "error": str(exc),
            }
            await self.events.emit("tool_completed", error_payload)
            return error_payload

    @staticmethod
    def _describe_tier3_risk(spec: ToolSpec, args: Dict[str, Any]) -> str:
        formatted_args = ", ".join(f"{k}={repr(v)[:80]}" for k, v in args.items()) or "no arguments"
        return f"External or destructive operation '{spec.name}' ({spec.module}) with {formatted_args}."

    @staticmethod
    def _summarize_result(result_data: Any) -> str:
        if isinstance(result_data, dict):
            if "summary" in result_data and isinstance(result_data["summary"], str):
                return result_data["summary"][:280]
            if "message" in result_data and isinstance(result_data["message"], str):
                return result_data["message"][:280]
            return f"Returned keys: {', '.join(list(result_data.keys())[:6])}"
        return str(result_data)[:280]
