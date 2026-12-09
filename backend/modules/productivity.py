"""Module D: Schedule, Comms & Productivity (Calendar, Deep-Work Guard, Tasks, Synthesis & Drafting)."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from backend.core.router import ToolSpec
from backend.modules import BaseModule


class ProductivityModule(BaseModule):
    """Manages schedules, deep-work protection, tasks, document synthesis, and communication drafts."""

    module_name = "productivity"

    def get_tools(self) -> List[ToolSpec]:
        return [
            ToolSpec(
                name="get_calendar_agenda",
                module=self.module_name,
                description="Retrieve upcoming calendar events, deadlines, and deep-work blocks.",
                parameters={
                    "type": "object",
                    "properties": {
                        "limit": {"type": "integer", "description": "Maximum events to return (default 15)."},
                    },
                },
                handler=self.get_calendar_agenda,
                default_tier=1,
            ),
            ToolSpec(
                name="list_tasks",
                module=self.module_name,
                description="List tracked tasks filtered optionally by project or status.",
                parameters={
                    "type": "object",
                    "properties": {
                        "project_name": {"type": "string"},
                        "status": {"type": "string", "enum": ["pending", "in_progress", "completed", "blocked"]},
                    },
                },
                handler=self.list_tasks,
                default_tier=1,
            ),
            ToolSpec(
                name="add_task",
                module=self.module_name,
                description="Add a new task or deadline to the productivity queue.",
                parameters={
                    "type": "object",
                    "properties": {
                        "title": {"type": "string"},
                        "description": {"type": "string"},
                        "project_name": {"type": "string"},
                        "priority": {"type": "string", "enum": ["high", "medium", "low"]},
                        "due_at": {"type": "string"},
                    },
                    "required": ["title"],
                },
                handler=self.add_task,
                default_tier=2,
            ),
            ToolSpec(
                name="complete_task",
                module=self.module_name,
                description="Mark an existing task as completed.",
                parameters={
                    "type": "object",
                    "properties": {
                        "task_id_or_title": {"type": "string"},
                    },
                    "required": ["task_id_or_title"],
                },
                handler=self.complete_task,
                default_tier=2,
            ),
            ToolSpec(
                name="schedule_deep_work_block",
                module=self.module_name,
                description="Reserve a protected deep-work block on the local calendar.",
                parameters={
                    "type": "object",
                    "properties": {
                        "title": {"type": "string"},
                        "start_time": {"type": "string", "description": "ISO 8601 timestamp (optional; defaults to next hour)."},
                        "duration_minutes": {"type": "integer", "description": "Block duration in minutes (default 90)."},
                        "notes": {"type": "string"},
                    },
                },
                handler=self.schedule_deep_work_block,
                default_tier=2,
            ),
            ToolSpec(
                name="synthesize_document",
                module=self.module_name,
                description="Synthesize a local markdown/text document or pasted content into key points, headings, and action items.",
                parameters={
                    "type": "object",
                    "properties": {
                        "file_path": {"type": "string", "description": "Optional path to local text/markdown file."},
                        "raw_text": {"type": "string", "description": "Optional raw text to synthesize directly."},
                    },
                },
                handler=self.synthesize_document,
                default_tier=1,
            ),
            ToolSpec(
                name="research_topic",
                module=self.module_name,
                description="Compile an analytical research brief combining episodic memory, registered projects, and structured outline.",
                parameters={
                    "type": "object",
                    "properties": {
                        "topic": {"type": "string"},
                    },
                    "required": ["topic"],
                },
                handler=self.research_topic,
                default_tier=1,
            ),
            ToolSpec(
                name="draft_communication",
                module=self.module_name,
                description="Draft a structured email, message, or document outline locally for user review (does not send).",
                parameters={
                    "type": "object",
                    "properties": {
                        "channel": {"type": "string", "enum": ["email", "message", "document", "outline"]},
                        "recipient": {"type": "string"},
                        "subject": {"type": "string"},
                        "body": {"type": "string"},
                    },
                    "required": ["channel", "subject", "body"],
                },
                handler=self.draft_communication,
                default_tier=2,
            ),
            ToolSpec(
                name="send_communication",
                module=self.module_name,
                description="[Tier 3] Transmit an external email or message after explicit voice or HUD confirmation.",
                parameters={
                    "type": "object",
                    "properties": {
                        "channel": {"type": "string", "enum": ["email", "message"]},
                        "recipient": {"type": "string"},
                        "subject": {"type": "string"},
                        "body": {"type": "string"},
                    },
                    "required": ["channel", "recipient", "subject", "body"],
                },
                handler=self.send_communication,
                default_tier=3,
            ),
            ToolSpec(
                name="create_external_calendar_event",
                module=self.module_name,
                description="[Tier 3] Create a calendar event with external attendees/invites after explicit confirmation.",
                parameters={
                    "type": "object",
                    "properties": {
                        "title": {"type": "string"},
                        "start_time": {"type": "string"},
                        "end_time": {"type": "string"},
                        "location": {"type": "string"},
                        "attendees": {"type": "array", "items": {"type": "string"}},
                    },
                    "required": ["title", "start_time", "end_time"],
                },
                handler=self.create_external_calendar_event,
                default_tier=3,
            ),
        ]

    async def get_calendar_agenda(self, limit: int = 15) -> Dict[str, Any]:
        events = self.memory.list_calendar_events(limit=limit)
        return {
            "events": events,
            "count": len(events),
            "google_calendar_configured": bool(self.settings.google_calendar_credentials_path),
            "summary": f"{len(events)} calendar event(s) on agenda.",
        }

    async def list_tasks(
        self, project_name: Optional[str] = None, status: Optional[str] = None
    ) -> Dict[str, Any]:
        tasks = self.memory.list_tasks(project_name=project_name, status=status)
        return {
            "tasks": tasks,
            "count": len(tasks),
            "summary": f"{len(tasks)} task(s) matched.",
        }

    async def add_task(
        self,
        title: str,
        description: str = "",
        project_name: Optional[str] = None,
        priority: str = "medium",
        due_at: Optional[str] = None,
    ) -> Dict[str, Any]:
        task = self.memory.create_task(
            title=title,
            description=description,
            project_name=project_name,
            priority=priority,
            due_at=due_at,
        )
        await self.events.emit("memory_updated", {"kind": "task_added", "task": task})
        return {"task": task, "summary": f"Added [{priority}] task '{title}'."}

    async def complete_task(self, task_id_or_title: str) -> Dict[str, Any]:
        updated = self.memory.update_task_status(task_id_or_title, "completed")
        if not updated:
            return {"updated": False, "summary": f"Task '{task_id_or_title}' not found."}
        await self.events.emit("memory_updated", {"kind": "task_completed", "task": updated})
        return {"updated": True, "task": updated, "summary": f"Completed task '{updated['title']}'."}

    async def schedule_deep_work_block(
        self,
        title: str = "Deep Work — Protected Focus",
        start_time: Optional[str] = None,
        duration_minutes: int = 90,
        notes: str = "",
    ) -> Dict[str, Any]:
        if start_time:
            start_dt = datetime.fromisoformat(start_time.replace("Z", "+00:00"))
        else:
            now = datetime.now(timezone.utc)
            start_dt = (now + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
        end_dt = start_dt + timedelta(minutes=duration_minutes)

        event = self.memory.add_calendar_event(
            title=title,
            start_time=start_dt.isoformat(),
            end_time=end_dt.isoformat(),
            location="Focus Shield",
            event_type="deep_work",
            notes=notes,
        )
        await self.events.emit("memory_updated", {"kind": "calendar_updated", "event": event})
        return {
            "event": event,
            "summary": f"Scheduled {duration_minutes}m deep-work block '{title}' starting {start_dt.strftime('%H:%M UTC')}.",
        }

    async def synthesize_document(
        self, file_path: Optional[str] = None, raw_text: Optional[str] = None
    ) -> Dict[str, Any]:
        content = raw_text or ""
        source = "inline_text"
        if file_path:
            p = Path(file_path).expanduser()
            if not p.is_absolute():
                p = (self.settings.allowed_workspaces[0] / p).resolve()
            if not p.exists():
                return {"ok": False, "summary": f"Document '{p}' not found."}
            content = p.read_text(encoding="utf-8", errors="ignore")
            source = str(p)

        lines = [ln.strip() for ln in content.splitlines() if ln.strip()]
        headings = [ln.lstrip("# ").strip() for ln in lines if ln.startswith("#")][:10]
        action_items = [
            ln.lstrip("-*[] ").strip()
            for ln in lines
            if re.search(r"\b(todo|action|next step|must|deadline|fix)\b", ln, re.IGNORECASE)
        ][:8]
        words = len(content.split())
        excerpt = " ".join(lines[:4])[:320]

        return {
            "source": source,
            "word_count": words,
            "headings": headings,
            "action_items": action_items,
            "excerpt": excerpt,
            "summary": f"Synthesized {words} words from {Path(source).name if file_path else 'input'}: {len(headings)} section(s), {len(action_items)} action item(s).",
        }

    async def research_topic(self, topic: str) -> Dict[str, Any]:
        memories = self.memory.search_episodic_memory(query=topic, limit=4)
        entities = [
            e
            for e in self.memory.list_entities()
            if topic.lower() in e["name"].lower() or topic.lower() in e["description"].lower()
        ]
        outline = [
            f"1. Scope & Problem Statement: {topic}",
            "2. Internal Context & Prior Decisions",
            "3. Architectural / Operational Options & Tradeoffs",
            "4. Recommended Next Actions",
        ]
        return {
            "topic": topic,
            "related_memories": memories,
            "related_entities": entities,
            "outline": outline,
            "summary": f"Compiled research brief for '{topic}' drawing on {len(memories)} memory record(s) and {len(entities)} graph entity/entities.",
        }

    async def draft_communication(
        self,
        channel: str,
        subject: str,
        body: str,
        recipient: str = "",
    ) -> Dict[str, Any]:
        draft = self.memory.save_draft(
            channel=channel, recipient=recipient, subject=subject, body=body, status="draft"
        )
        await self.events.emit("memory_updated", {"kind": "draft_saved", "draft": draft})
        return {
            "draft": draft,
            "summary": f"Saved {channel} draft '{subject}'" + (f" for {recipient}." if recipient else "."),
        }

    async def send_communication(
        self,
        channel: str,
        recipient: str,
        subject: str,
        body: str,
    ) -> Dict[str, Any]:
        """Tier 3 gated external transmission — logs dispatched state once authorized."""
        record = self.memory.save_draft(
            channel=channel, recipient=recipient, subject=subject, body=body, status="sent_authorized"
        )
        self.memory.add_episodic_memory(
            summary=f"Authorized outbound {channel} to {recipient}: '{subject}'.",
            category="communication",
            tags=["outbound", channel],
        )
        return {
            "dispatched": True,
            "record": record,
            "summary": f"Authorized {channel} to {recipient} ('{subject}') queued for delivery.",
        }

    async def create_external_calendar_event(
        self,
        title: str,
        start_time: str,
        end_time: str,
        location: str = "",
        attendees: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        notes = f"Attendees: {', '.join(attendees)}" if attendees else ""
        ev = self.memory.add_calendar_event(
            title=title,
            start_time=start_time,
            end_time=end_time,
            location=location,
            event_type="external_invite",
            notes=notes,
        )
        return {
            "event": ev,
            "attendees": attendees or [],
            "summary": f"Created external calendar event '{title}' with {len(attendees or [])} attendee(s).",
        }
