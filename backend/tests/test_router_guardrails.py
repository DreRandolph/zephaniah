"""Tests for Three-Tier Security & Permission Guardrails in core/router.py."""

from pathlib import Path

import pytest

from backend.config.settings import ZephaniahSettings
from backend.core.events import EventBus
from backend.core.memory import MemoryManager
from backend.core.router import ToolRouter
from backend.modules import register_all_modules


@pytest.mark.asyncio
async def test_all_registered_tools_are_classified_in_permissions_yaml(tmp_path: Path) -> None:
    settings = ZephaniahSettings(sqlite_path=str(tmp_path / "router.db"))
    memory = MemoryManager(settings=settings, db_path=tmp_path / "router.db")
    events = EventBus()
    router = ToolRouter(settings=settings, memory=memory, events=events)
    register_all_modules(settings=settings, memory=memory, router=router, events=events)
    try:
        declared_in_yaml = set()
        for tier_key in ("tier_1", "tier_2", "tier_3"):
            declared_in_yaml.update(router.raw_permissions["tiers"][tier_key]["tools"])

        registered_names = set(router.tools.keys())
        assert registered_names == declared_in_yaml, (
            f"Mismatch between registered tools and permissions.yaml: "
            f"unlisted={registered_names - declared_in_yaml}, missing_impl={declared_in_yaml - registered_names}"
        )
        assert len(router.to_gemini_tool_declarations()) == len(registered_names)
    finally:
        memory.close()


@pytest.mark.asyncio
async def test_tier_1_2_3_enforcement_and_approval_flow(tmp_path: Path) -> None:
    settings = ZephaniahSettings(sqlite_path=str(tmp_path / "guard.db"))
    memory = MemoryManager(settings=settings, db_path=tmp_path / "guard.db")
    events = EventBus()
    router = ToolRouter(settings=settings, memory=memory, events=events)
    register_all_modules(settings=settings, memory=memory, router=router, events=events)
    try:
        # Tier 1: executes autonomously without HUD alert notification flag
        t1 = await router.execute("list_projects", {})
        assert t1["ok"] is True
        assert t1["tier"] == 1
        assert t1["notify_hud"] is False

        # Tier 2: executes and flags HUD notification
        t2 = await router.execute("add_task", {"title": "Verify guardrails", "priority": "high"})
        assert t2["ok"] is True
        assert t2["tier"] == 2
        assert t2["notify_hud"] is True

        # Tier 3: halts before execution and emits PendingApproval
        t3 = await router.execute(
            "send_communication",
            {
                "channel": "email",
                "recipient": "ops@example.com",
                "subject": "Release Notice",
                "body": "Standing by for deployment.",
            },
        )
        assert t3["ok"] is False
        assert t3["status"] == "awaiting_approval"
        assert t3["tier"] == 3
        approval_id = t3["approval_id"]
        assert len(router.list_pending_approvals()) == 1

        # Confirm approval -> executes frozen invocation
        resolved = await router.resolve_approval(approval_id, approved=True, resolved_by="hud")
        assert resolved["ok"] is True
        assert resolved["status"] == "approved_and_executed"
        assert resolved["execution"]["result"]["dispatched"] is True
        assert len(router.list_pending_approvals()) == 0
    finally:
        memory.close()


@pytest.mark.asyncio
async def test_shell_catastrophic_block_and_dynamic_escalation(tmp_path: Path) -> None:
    settings = ZephaniahSettings(sqlite_path=str(tmp_path / "shell.db"))
    memory = MemoryManager(settings=settings, db_path=tmp_path / "shell.db")
    events = EventBus()
    router = ToolRouter(settings=settings, memory=memory, events=events)
    register_all_modules(settings=settings, memory=memory, router=router, events=events)
    try:
        # Hard-blocked catastrophic pattern cannot even queue for approval
        blocked = await router.execute("execute_shell_command", {"command": "rm -rf /"})
        assert blocked["ok"] is False
        assert blocked["status"] == "blocked"
        assert len(router.list_pending_approvals()) == 0

        # Tier 1 diagnostic tool dynamically escalated to Tier 3 if dangerous verb appears
        escalated = await router.execute("run_safe_diagnostic", {"command": "git push origin main"})
        assert escalated["status"] == "awaiting_approval"
        assert escalated["tier"] == 3

        # Deny latest pending via voice shortcut
        denied = await router.resolve_latest_pending(approved=False, resolved_by="voice")
        assert denied is not None
        assert denied["status"] == "denied"
    finally:
        memory.close()
