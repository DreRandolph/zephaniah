"""Module F: Ambient Daily OS (Morning Briefing, Weather/Transit, Routines & Deep-Work Shield)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import httpx

from backend.core.router import ToolSpec
from backend.modules import BaseModule


class DailyOSModule(BaseModule):
    """Delivers contextual morning briefings, daily debriefs, transit advisories, and routine tracking."""

    module_name = "daily_os"

    def get_tools(self) -> List[ToolSpec]:
        return [
            ToolSpec(
                name="check_weather_and_transit",
                module=self.module_name,
                description="Fetch local weather conditions and estimated commute window for the next location.",
                parameters={
                    "type": "object",
                    "properties": {
                        "location": {"type": "string", "description": "Optional city/location override."},
                    },
                },
                handler=self.check_weather_and_transit,
                default_tier=1,
            ),
            ToolSpec(
                name="generate_morning_briefing",
                module=self.module_name,
                description="Compose a contextual morning briefing uniting weather, transit, calendar priorities, tasks, routines, and project health.",
                parameters={"type": "object", "properties": {}},
                handler=self.generate_morning_briefing,
                default_tier=1,
            ),
            ToolSpec(
                name="get_daily_debrief",
                module=self.module_name,
                description="Review completed vs. incomplete tasks, active projects, and propose a prioritized next-day plan.",
                parameters={"type": "object", "properties": {}},
                handler=self.get_daily_debrief,
                default_tier=1,
            ),
            ToolSpec(
                name="list_routines",
                module=self.module_name,
                description="List all tracked recurring routines, scheduled times, and streaks.",
                parameters={"type": "object", "properties": {}},
                handler=self.list_routines,
                default_tier=1,
            ),
            ToolSpec(
                name="upsert_routine",
                module=self.module_name,
                description="Create or update a recurring daily/weekly routine or habit.",
                parameters={
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "cadence": {"type": "string", "enum": ["daily", "weekdays", "weekly"]},
                        "scheduled_time": {"type": "string", "description": "24h HH:MM format, e.g. 07:30."},
                        "category": {"type": "string"},
                        "notes": {"type": "string"},
                    },
                    "required": ["name"],
                },
                handler=self.upsert_routine,
                default_tier=2,
            ),
            ToolSpec(
                name="log_routine_completion",
                module=self.module_name,
                description="Mark a recurring routine as completed today and increment its streak.",
                parameters={
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                    },
                    "required": ["name"],
                },
                handler=self.log_routine_completion,
                default_tier=2,
            ),
            ToolSpec(
                name="set_deep_work_mode",
                module=self.module_name,
                description="Enable or disable Deep Work mode to keep updates brief and suppress low-priority daemon alerts.",
                parameters={
                    "type": "object",
                    "properties": {
                        "enabled": {"type": "boolean"},
                        "label": {"type": "string", "description": "Optional focus task label."},
                    },
                    "required": ["enabled"],
                },
                handler=self.set_deep_work_mode,
                default_tier=2,
            ),
        ]

    async def check_weather_and_transit(self, location: Optional[str] = None) -> Dict[str, Any]:
        loc = location or self.settings.default_location
        weather_info = {
            "location": loc,
            "condition": "Clear / Temperate (local estimate — set OPENWEATHER_API_KEY for live telemetry)",
            "temperature_c": 18.0,
            "live": False,
        }
        if self.settings.openweather_api_key:
            try:
                async with httpx.AsyncClient(timeout=6.0) as client:
                    resp = await client.get(
                        "https://api.openweathermap.org/data/2.5/weather",
                        params={"q": loc, "appid": self.settings.openweather_api_key, "units": "metric"},
                    )
                if resp.status_code == 200:
                    data = resp.json()
                    weather_info = {
                        "location": data.get("name", loc),
                        "condition": data["weather"][0]["description"].title(),
                        "temperature_c": round(float(data["main"]["temp"]), 1),
                        "live": True,
                    }
            except Exception:
                pass

        events = self.memory.list_calendar_events(limit=5)
        next_physical = next(
            (e for e in events if e.get("location") and e["location"].lower() not in {"remote", "online", "focus shield"}),
            None,
        )
        transit = (
            f"Next off-site appointment '{next_physical['title']}' at {next_physical['location']} (allow ~25m transit)."
            if next_physical
            else "No off-site transit required on current schedule."
        )
        return {
            "weather": weather_info,
            "transit": transit,
            "summary": f"{weather_info['location']}: {weather_info['temperature_c']}°C, {weather_info['condition']}. {transit}",
        }

    async def generate_morning_briefing(self) -> Dict[str, Any]:
        now_str = datetime.now(timezone.utc).strftime("%A, %B %d · %H:%M UTC")
        weather_transit = await self.check_weather_and_transit()
        events = self.memory.list_calendar_events(limit=6)
        pending_tasks = self.memory.list_tasks(status="pending")[:5]
        projects = self.memory.list_entities("project")
        routines = self.memory.list_routines()

        sections = [
            f"Morning Briefing ({now_str}).",
            f"Environment: {weather_transit['summary']}",
            f"Agenda: {len(events)} scheduled event(s); {len(pending_tasks)} pending task(s).",
            f"Projects: {len(projects)} active project(s) tracked"
            + (f" ({', '.join(p['name'] for p in projects[:4])})." if projects else " — blank slate ready for onboarding."),
        ]
        if pending_tasks:
            top = "; ".join(f"[{t['priority']}] {t['title']}" for t in pending_tasks[:3])
            sections.append(f"Top Priorities: {top}.")
        if routines:
            sections.append(f"Routines Scheduled: {len(routines)} tracked ({', '.join(r['name'] for r in routines[:3])}).")

        briefing_text = " ".join(sections)
        return {
            "generated_at": now_str,
            "weather": weather_transit["weather"],
            "transit": weather_transit["transit"],
            "events": events,
            "pending_tasks": pending_tasks,
            "projects": projects,
            "routines": routines,
            "briefing_text": briefing_text,
            "summary": briefing_text[:260],
        }

    async def get_daily_debrief(self) -> Dict[str, Any]:
        completed = self.memory.list_tasks(status="completed")
        pending = self.memory.list_tasks(status="pending")
        projects = self.memory.list_entities("project")
        routines = self.memory.list_routines()

        proposed_plan: List[str] = []
        for t in pending[:3]:
            proposed_plan.append(f"Advance [{t['priority']}] {t['title']}" + (f" ({t['project_name']})" if t["project_name"] else ""))
        if not proposed_plan:
            proposed_plan.append("Review active projects and protect a 90-minute morning deep-work block.")

        debrief_text = (
            f"Daily Debrief: {len(completed)} task(s) completed, {len(pending)} remaining across {len(projects)} project(s), "
            f"and {len(routines)} routine(s) tracked. Proposed next-day plan: " + "; ".join(proposed_plan) + "."
        )
        return {
            "completed_count": len(completed),
            "pending_count": len(pending),
            "pending_tasks": pending[:6],
            "proposed_tomorrow_plan": proposed_plan,
            "debrief_text": debrief_text,
            "summary": debrief_text[:260],
        }

    async def list_routines(self) -> Dict[str, Any]:
        items = self.memory.list_routines()
        return {"routines": items, "count": len(items), "summary": f"Tracking {len(items)} routine(s)."}

    async def upsert_routine(
        self,
        name: str,
        cadence: str = "daily",
        scheduled_time: str = "09:00",
        category: str = "general",
        notes: str = "",
    ) -> Dict[str, Any]:
        routine = self.memory.upsert_routine(
            name=name, cadence=cadence, scheduled_time=scheduled_time, category=category, notes=notes
        )
        self.memory.upsert_entity("routine", name, description=f"{cadence} at {scheduled_time}")
        await self.events.emit("memory_updated", {"kind": "routine_upserted", "routine": routine})
        return {"routine": routine, "summary": f"Saved {cadence} routine '{name}' at {scheduled_time}."}

    async def log_routine_completion(self, name: str) -> Dict[str, Any]:
        updated = self.memory.complete_routine(name)
        if not updated:
            return {"updated": False, "summary": f"Routine '{name}' not found."}
        await self.events.emit("memory_updated", {"kind": "routine_completed", "routine": updated})
        return {
            "updated": True,
            "routine": updated,
            "summary": f"Logged completion for '{updated['name']}' (streak: {updated['streak']}).",
        }

    async def set_deep_work_mode(self, enabled: bool, label: str = "") -> Dict[str, Any]:
        self.memory.working.deep_work_mode = enabled
        self.memory.working.deep_work_label = label if enabled else ""
        await self.events.emit(
            "deep_work_changed",
            {"enabled": enabled, "label": self.memory.working.deep_work_label},
        )
        return {
            "deep_work_mode": enabled,
            "label": self.memory.working.deep_work_label,
            "summary": f"Deep Work mode {'enabled' if enabled else 'disabled'}.",
        }
