"""Proactive Background Daemons ("Jarvis Initiative") powered by APScheduler.

Daemons:
  1. Workspace & Integration Watcher (every 5 min):
       Polls registered git repositories and external REST/hardware integrations
       for dirty trees, failures, or completed jobs.
  2. Schedule & Transit Guard (every 15 min):
       Inspects upcoming calendar events, computes departure buffers for physical
       locations, and issues timely warnings.
  3. Daily Debrief & Planner (daily at 20:00):
       Reviews incomplete tasks, active project progress, and routine streaks,
       records an episodic debrief, and proposes a concrete next-day plan.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from backend.config.settings import ZephaniahSettings
from backend.core.events import EventBus
from backend.core.memory import MemoryManager
from backend.core.router import ToolRouter

logger = logging.getLogger("zephaniah.scheduler")


class ProactiveScheduler:
    """Runs lightweight background watchers and emits high-value HUD alerts."""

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
        self._scheduler = AsyncIOScheduler(timezone=settings.timezone)
        self._running = False
        self._last_runs: Dict[str, Dict[str, Any]] = {}

    def start(self) -> None:
        if self._running or not self.settings.daemons_enabled:
            return

        self._scheduler.add_job(
            self.run_workspace_and_integration_watcher,
            trigger=IntervalTrigger(minutes=self.settings.workspace_poll_minutes),
            id="workspace_watcher",
            name="Workspace & Integration Watcher",
            replace_existing=True,
        )
        self._scheduler.add_job(
            self.run_schedule_and_transit_guard,
            trigger=IntervalTrigger(minutes=self.settings.schedule_poll_minutes),
            id="schedule_transit_guard",
            name="Schedule & Transit Guard",
            replace_existing=True,
        )
        self._scheduler.add_job(
            self.run_daily_debrief_and_planner,
            trigger=CronTrigger(
                hour=self.settings.debrief_hour,
                minute=self.settings.debrief_minute,
                timezone=self.settings.timezone,
            ),
            id="daily_debrief",
            name="Daily Debrief & Planner",
            replace_existing=True,
        )
        self._scheduler.start()
        self._running = True
        logger.info(
            "ProactiveScheduler started (workspace=%dm, schedule=%dm, debrief=%02d:%02d %s).",
            self.settings.workspace_poll_minutes,
            self.settings.schedule_poll_minutes,
            self.settings.debrief_hour,
            self.settings.debrief_minute,
            self.settings.timezone,
        )

    def stop(self) -> None:
        if self._running:
            self._scheduler.shutdown(wait=False)
            self._running = False

    def status(self) -> Dict[str, Any]:
        jobs_info: List[Dict[str, Any]] = []
        if self._running:
            for job in self._scheduler.get_jobs():
                jobs_info.append(
                    {
                        "id": job.id,
                        "name": job.name,
                        "next_run_time": job.next_run_time.isoformat() if job.next_run_time else None,
                        "last_run": self._last_runs.get(job.id),
                    }
                )
        else:
            for jid, name in (
                ("workspace_watcher", "Workspace & Integration Watcher"),
                ("schedule_transit_guard", "Schedule & Transit Guard"),
                ("daily_debrief", "Daily Debrief & Planner"),
            ):
                jobs_info.append(
                    {
                        "id": jid,
                        "name": name,
                        "next_run_time": None,
                        "last_run": self._last_runs.get(jid),
                    }
                )
        return {
            "enabled": self.settings.daemons_enabled,
            "running": self._running,
            "jobs": jobs_info,
        }

    async def run_daemon_now(self, job_id: str) -> Dict[str, Any]:
        dispatch = {
            "workspace_watcher": self.run_workspace_and_integration_watcher,
            "schedule_transit_guard": self.run_schedule_and_transit_guard,
            "daily_debrief": self.run_daily_debrief_and_planner,
        }
        fn = dispatch.get(job_id)
        if not fn:
            return {"ok": False, "error": f"Unknown daemon '{job_id}'."}
        return await fn(manual=True)

    # ------------------------------------------------------------------
    # Daemon 1: Workspace & Integration Watcher (Every 5 min)
    # ------------------------------------------------------------------
    async def run_workspace_and_integration_watcher(self, manual: bool = False) -> Dict[str, Any]:
        now = datetime.now(timezone.utc).isoformat()
        findings: List[str] = []
        severity = "info"

        # 1. Inspect registered projects for uncommitted git changes
        projects = self.memory.list_entities("project")
        for proj in projects:
            local_path = proj.get("attributes", {}).get("local_path")
            if local_path:
                res = await self.router.execute(
                    "git_status_summary", {"repo_path": local_path}, actor="daemon:workspace_watcher"
                )
                data = res.get("result", {}) if res.get("ok") else {}
                changed = data.get("changed_count", 0)
                if changed > 0:
                    findings.append(
                        f"Project '{proj['name']}' on branch `{data.get('branch', 'unknown')}` has {changed} uncommitted change(s)."
                    )

        # 2. Poll registered integrations
        integrations = self.memory.list_integrations()
        for integ in integrations:
            res = await self.router.execute(
                "poll_integration_status", {"name": integ["name"]}, actor="daemon:workspace_watcher"
            )
            data = res.get("result", {}) if res.get("ok") else {}
            if not data.get("healthy", True):
                severity = "warning"
                findings.append(
                    f"Integration '{integ['name']}' reported degraded status: {data.get('detail', 'unreachable')}."
                )

        summary = (
            " ".join(findings)
            if findings
            else f"All {len(projects)} project(s) and {len(integrations)} integration(s) nominal."
        )
        record = {
            "ok": True,
            "daemon": "workspace_watcher",
            "timestamp": now,
            "severity": severity,
            "findings": findings,
            "summary": summary,
        }
        self._last_runs["workspace_watcher"] = record

        # Only interrupt the user if high-value event occurred or manually triggered
        should_notify = manual or (
            bool(findings) and (severity == "warning" or not self.memory.working.deep_work_mode)
        )
        if should_notify:
            await self.events.emit("daemon_alert", record)
        return record

    # ------------------------------------------------------------------
    # Daemon 2: Schedule & Transit Guard (Every 15 min)
    # ------------------------------------------------------------------
    async def run_schedule_and_transit_guard(self, manual: bool = False) -> Dict[str, Any]:
        now_dt = datetime.now(timezone.utc)
        events = self.memory.list_calendar_events(limit=25)
        warnings: List[str] = []

        for ev in events:
            try:
                start_dt = datetime.fromisoformat(ev["start_time"].replace("Z", "+00:00"))
                if start_dt.tzinfo is None:
                    start_dt = start_dt.replace(tzinfo=timezone.utc)
            except ValueError:
                continue

            delta_min = int((start_dt - now_dt).total_seconds() // 60)
            if 0 <= delta_min <= 90:
                loc = (ev.get("location") or "").strip()
                if loc and loc.lower() not in {"remote", "zoom", "meet", "online", "virtual"}:
                    est_commute = 25  # Default heuristic when external maps API is unconfigured
                    buffer = delta_min - est_commute
                    if buffer <= 15:
                        warnings.append(
                            f"Departure advisory: '{ev['title']}' at {loc} begins in {delta_min}m "
                            f"(est. {est_commute}m transit — depart shortly)."
                        )
                    else:
                        warnings.append(
                            f"Upcoming in {delta_min}m: '{ev['title']}' at {loc} (est. {est_commute}m commute)."
                        )
                elif delta_min <= 20:
                    warnings.append(f"Upcoming in {delta_min}m: '{ev['title']}'.")

        summary = (
            " ".join(warnings)
            if warnings
            else f"Schedule clear for the next 90 minutes ({len(events)} total calendar event(s) tracked)."
        )
        record = {
            "ok": True,
            "daemon": "schedule_transit_guard",
            "timestamp": now_dt.isoformat(),
            "severity": "warning" if warnings else "info",
            "warnings": warnings,
            "summary": summary,
        }
        self._last_runs["schedule_transit_guard"] = record

        if manual or warnings:
            await self.events.emit("daemon_alert", record)
        return record

    # ------------------------------------------------------------------
    # Daemon 3: Daily Debrief & Planner (Daily at 8:00 PM)
    # ------------------------------------------------------------------
    async def run_daily_debrief_and_planner(self, manual: bool = False) -> Dict[str, Any]:
        now = datetime.now(timezone.utc).isoformat()
        res = await self.router.execute("get_daily_debrief", {}, actor="daemon:daily_debrief")
        data = res.get("result", {}) if res.get("ok") else {}
        summary = data.get("debrief_text", "Daily debrief complete.")

        # Persist debrief into Tier 2 Episodic Memory
        self.memory.add_episodic_memory(
            summary=summary,
            category="daily_debrief",
            tags=["debrief", "planner"],
        )

        record = {
            "ok": True,
            "daemon": "daily_debrief",
            "timestamp": now,
            "severity": "info",
            "summary": summary,
            "plan": data.get("proposed_tomorrow_plan", []),
        }
        self._last_runs["daily_debrief"] = record
        await self.events.emit("daemon_alert", record)
        return record
