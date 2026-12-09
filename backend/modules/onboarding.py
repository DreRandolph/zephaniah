"""Module A: Interactive Onboarding, Project Mapper & Memory Inspection Tools."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from backend.core.router import ToolSpec
from backend.modules import BaseModule

ONBOARDING_QUESTIONS = [
    {
        "key": "identity",
        "prompt": "Step 1 of 5 — How should I address you, what is your primary role or focus, and what city/timezone are you operating in?",
    },
    {
        "key": "projects",
        "prompt": "Step 2 of 5 — Tell me about your active projects (comma-separated names or brief descriptions) and any local workspace directories you want monitored.",
    },
    {
        "key": "tools",
        "prompt": "Step 3 of 5 — Which core tools, languages, repositories, or external APIs do you rely on daily (e.g., GitHub, Python, React, Google Calendar, Supabase)?",
    },
    {
        "key": "routines",
        "prompt": "Step 4 of 5 — What are your preferred deep-work hours and recurring daily routines or habits I should protect and track?",
    },
    {
        "key": "goals",
        "prompt": "Step 5 of 5 — Finally, what are your top 1–3 high-priority goals for the current month?",
    },
]


class OnboardingModule(BaseModule):
    """Guides blank-slate discovery interviews and dynamic project registration."""

    module_name = "onboarding"

    def get_tools(self) -> List[ToolSpec]:
        return [
            ToolSpec(
                name="get_onboarding_status",
                module=self.module_name,
                description="Check whether first-boot onboarding is completed, in progress, or blank slate.",
                parameters={"type": "object", "properties": {}},
                handler=self.get_onboarding_status,
                default_tier=1,
            ),
            ToolSpec(
                name="start_onboarding_interview",
                module=self.module_name,
                description="Start or restart the interactive 5-step first-boot discovery interview.",
                parameters={"type": "object", "properties": {}},
                handler=self.start_onboarding_interview,
                default_tier=2,
            ),
            ToolSpec(
                name="record_onboarding_answer",
                module=self.module_name,
                description="Record the user's response for the current onboarding discovery step and advance to the next step.",
                parameters={
                    "type": "object",
                    "properties": {
                        "answer": {"type": "string", "description": "The user's natural language response."},
                        "step_key": {
                            "type": "string",
                            "description": "Optional explicit step key (identity, projects, tools, routines, goals).",
                        },
                    },
                    "required": ["answer"],
                },
                handler=self.record_onboarding_answer,
                default_tier=2,
            ),
            ToolSpec(
                name="register_project",
                module=self.module_name,
                description="Dynamically register a new tracked project profile with milestones, local file paths, and status checks.",
                parameters={
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "description": "Project name."},
                        "description": {"type": "string", "description": "Brief description of the project."},
                        "local_path": {"type": "string", "description": "Local workspace directory path."},
                        "repo_url": {"type": "string", "description": "Optional GitHub repository URL or owner/repo."},
                        "milestones": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Optional initial milestone titles.",
                        },
                        "tools": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Optional stack/tools used in the project.",
                        },
                    },
                    "required": ["name"],
                },
                handler=self.register_project,
                default_tier=2,
            ),
            ToolSpec(
                name="list_projects",
                module=self.module_name,
                description="List all registered projects in the Semantic Knowledge Graph.",
                parameters={"type": "object", "properties": {}},
                handler=self.list_projects,
                default_tier=1,
            ),
            ToolSpec(
                name="upsert_knowledge_entity",
                module=self.module_name,
                description="Add or update an entity (project, tool, goal, contact, routine, workspace) in the Semantic Knowledge Graph.",
                parameters={
                    "type": "object",
                    "properties": {
                        "entity_type": {
                            "type": "string",
                            "description": "Entity type: project, tool, goal, contact, routine, workspace, integration.",
                        },
                        "name": {"type": "string"},
                        "description": {"type": "string"},
                        "attributes": {"type": "object"},
                    },
                    "required": ["entity_type", "name"],
                },
                handler=self.upsert_knowledge_entity,
                default_tier=2,
            ),
            ToolSpec(
                name="get_knowledge_graph",
                module=self.module_name,
                description="Retrieve all entities and relationships stored in the Semantic Knowledge Graph.",
                parameters={"type": "object", "properties": {}},
                handler=self.get_knowledge_graph,
                default_tier=1,
            ),
            ToolSpec(
                name="search_memory",
                module=self.module_name,
                description="Semantically search episodic memories and knowledge graph entities.",
                parameters={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string"},
                        "limit": {"type": "integer"},
                        "project_name": {"type": "string"},
                    },
                    "required": ["query"],
                },
                handler=self.search_memory,
                default_tier=1,
            ),
            ToolSpec(
                name="store_episodic_memory",
                module=self.module_name,
                description="Store a timestamped summary of a decision, debugging insight, or event in Episodic Memory.",
                parameters={
                    "type": "object",
                    "properties": {
                        "summary": {"type": "string"},
                        "category": {"type": "string"},
                        "project_name": {"type": "string"},
                        "tags": {"type": "array", "items": {"type": "string"}},
                    },
                    "required": ["summary"],
                },
                handler=self.store_episodic_memory,
                default_tier=2,
            ),
            ToolSpec(
                name="get_working_context",
                module=self.module_name,
                description="Inspect current Working Context (active window, deep-work status, recent turns, timers).",
                parameters={"type": "object", "properties": {}},
                handler=self.get_working_context,
                default_tier=1,
            ),
        ]

    async def get_onboarding_status(self) -> Dict[str, Any]:
        state = self.memory.get_state(
            "onboarding_state",
            {"active": False, "completed": False, "step_index": 0, "answers": {}},
        )
        return {
            **state,
            "total_steps": len(ONBOARDING_QUESTIONS),
            "current_question": (
                ONBOARDING_QUESTIONS[state["step_index"]]
                if state.get("active") and state.get("step_index", 0) < len(ONBOARDING_QUESTIONS)
                else None
            ),
            "registered_projects": len(self.memory.list_entities("project")),
        }

    async def start_onboarding_interview(self) -> Dict[str, Any]:
        state = {
            "active": True,
            "completed": False,
            "step_index": 0,
            "answers": {},
            "started_at": datetime.now(timezone.utc).isoformat(),
        }
        self.memory.set_state("onboarding_state", state)
        first_q = ONBOARDING_QUESTIONS[0]["prompt"]
        await self.events.emit("memory_updated", {"kind": "onboarding_started"})
        return {
            "active": True,
            "step_index": 0,
            "total_steps": len(ONBOARDING_QUESTIONS),
            "prompt_message": (
                f"Good day. I am Zephaniah, initialized as a blank slate ready to learn your environment. {first_q}"
            ),
            "summary": "First-boot onboarding discovery interview initiated.",
        }

    async def record_onboarding_answer(
        self, answer: str, step_key: Optional[str] = None
    ) -> Dict[str, Any]:
        state = self.memory.get_state(
            "onboarding_state",
            {"active": True, "completed": False, "step_index": 0, "answers": {}},
        )
        idx = int(state.get("step_index", 0))
        if step_key:
            key = step_key
            matched = [i for i, q in enumerate(ONBOARDING_QUESTIONS) if q["key"] == step_key]
            if matched:
                idx = matched[0]
        else:
            if idx >= len(ONBOARDING_QUESTIONS):
                idx = len(ONBOARDING_QUESTIONS) - 1
            key = ONBOARDING_QUESTIONS[idx]["key"]

        answers = dict(state.get("answers", {}))
        answers[key] = answer.strip()
        self._ingest_onboarding_step(key, answer.strip())

        next_idx = idx + 1
        completed = next_idx >= len(ONBOARDING_QUESTIONS)
        new_state = {
            "active": not completed,
            "completed": completed,
            "step_index": next_idx,
            "answers": answers,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        self.memory.set_state("onboarding_state", new_state)
        self._sync_user_context_markdown(answers)
        await self.events.emit("memory_updated", {"kind": "onboarding_step", "step": key, "completed": completed})

        if completed:
            self.memory.add_episodic_memory(
                summary=f"Completed initial Zephaniah onboarding profile: {answers.get('identity', 'User profile configured')}.",
                category="onboarding",
                tags=["onboarding", "profile"],
            )
            return {
                "completed": True,
                "answers": answers,
                "prompt_message": (
                    "Onboarding complete. Your Semantic Knowledge Graph and user_context.md have been populated. "
                    "I am now monitoring your active projects and ready for commands."
                ),
                "summary": "Onboarding completed and user_context.md updated.",
            }

        next_q = ONBOARDING_QUESTIONS[next_idx]["prompt"]
        return {
            "completed": False,
            "recorded_step": key,
            "step_index": next_idx,
            "total_steps": len(ONBOARDING_QUESTIONS),
            "prompt_message": f"Recorded. {next_q}",
            "summary": f"Recorded onboarding step '{key}'.",
        }

    def _ingest_onboarding_step(self, key: str, answer: str) -> None:
        if key == "identity":
            self.memory.upsert_entity(
                "user_profile",
                "Primary User",
                description=answer,
                attributes={"raw_identity": answer},
            )
        elif key == "projects":
            parts = [p.strip() for p in answer.replace(";", ",").split(",") if p.strip()]
            for item in parts[:8]:
                self.memory.upsert_entity(
                    "project",
                    item[:64],
                    description=f"Registered during onboarding: {item}",
                    attributes={"status": "active", "source": "onboarding"},
                )
        elif key == "tools":
            parts = [p.strip() for p in answer.replace(";", ",").split(",") if p.strip()]
            for tool_name in parts[:12]:
                self.memory.upsert_entity(
                    "tool",
                    tool_name[:48],
                    description="Primary user tool/integration",
                    attributes={"source": "onboarding"},
                )
        elif key == "routines":
            parts = [p.strip() for p in answer.replace(";", ",").split(",") if p.strip()]
            for r in parts[:8]:
                self.memory.upsert_routine(name=r[:64], cadence="daily", scheduled_time="09:00", category="onboarding")
                self.memory.upsert_entity("routine", r[:64], description="Daily routine from onboarding")
        elif key == "goals":
            parts = [p.strip() for p in answer.replace(";", ",").split(",") if p.strip()]
            for goal in parts[:6]:
                self.memory.upsert_entity("goal", goal[:80], description="Priority goal from onboarding")

    async def register_project(
        self,
        name: str,
        description: str = "",
        local_path: str = "",
        repo_url: str = "",
        milestones: Optional[List[str]] = None,
        tools: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        resolved_path = ""
        if local_path:
            p = Path(local_path).expanduser()
            resolved_path = str(p.resolve()) if p.exists() else local_path

        project = self.memory.upsert_entity(
            entity_type="project",
            name=name,
            description=description or f"Tracked project {name}",
            attributes={
                "local_path": resolved_path,
                "repo_url": repo_url,
                "status": "active",
            },
        )
        self.memory.working.active_project = project["name"]

        created_milestones: List[Dict[str, Any]] = []
        for title in milestones or []:
            created_milestones.append(
                self.memory.create_task(
                    title=title,
                    project_name=project["name"],
                    priority="high",
                    is_milestone=True,
                )
            )

        for tool_name in tools or []:
            tool_ent = self.memory.upsert_entity("tool", tool_name, description=f"Used by {project['name']}")
            self.memory.add_relation(project["id"], tool_ent["id"], "uses_tool")

        self.memory.add_episodic_memory(
            summary=f"Registered project '{project['name']}' (path={resolved_path or 'unspecified'}, repo={repo_url or 'none'}).",
            category="project",
            project_name=project["name"],
            tags=["project", "registration"],
        )

        ob_state = self.memory.get_state("onboarding_state", {"answers": {}})
        self._sync_user_context_markdown(ob_state.get("answers", {}))
        await self.events.emit("memory_updated", {"kind": "project_registered", "project": project})

        return {
            "project": project,
            "milestones_created": created_milestones,
            "summary": f"Project '{project['name']}' registered in the Semantic Knowledge Graph with {len(created_milestones)} milestone(s).",
        }

    async def list_projects(self) -> Dict[str, Any]:
        projects = self.memory.list_entities("project")
        return {
            "projects": projects,
            "count": len(projects),
            "summary": f"Found {len(projects)} registered project(s).",
        }

    async def upsert_knowledge_entity(
        self,
        entity_type: str,
        name: str,
        description: str = "",
        attributes: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        entity = self.memory.upsert_entity(entity_type, name, description, attributes)
        await self.events.emit("memory_updated", {"kind": "entity_upserted", "entity": entity})
        return {
            "entity": entity,
            "summary": f"Saved {entity['entity_type']} '{entity['name']}' to the Semantic Knowledge Graph.",
        }

    async def get_knowledge_graph(self) -> Dict[str, Any]:
        graph = self.memory.get_knowledge_graph()
        return {
            **graph,
            "summary": f"Knowledge graph contains {len(graph['entities'])} entity/entities and {len(graph['edges'])} relation(s).",
        }

    async def search_memory(
        self, query: str, limit: int = 5, project_name: Optional[str] = None
    ) -> Dict[str, Any]:
        episodes = self.memory.search_episodic_memory(query=query, limit=limit, project_name=project_name)
        q_lower = query.lower()
        entities = [
            e
            for e in self.memory.list_entities()
            if q_lower in e["name"].lower()
            or q_lower in e["description"].lower()
            or any(tok in e["name"].lower() for tok in q_lower.split() if len(tok) > 3)
        ]
        return {
            "query": query,
            "episodes": episodes,
            "matching_entities": entities[:limit],
            "summary": f"Retrieved {len(episodes)} episodic match(es) and {len(entities)} knowledge entity match(es).",
        }

    async def store_episodic_memory(
        self,
        summary: str,
        category: str = "decision",
        project_name: Optional[str] = None,
        tags: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        record = self.memory.add_episodic_memory(
            summary=summary, category=category, project_name=project_name, tags=tags
        )
        await self.events.emit("memory_updated", {"kind": "episodic_stored", "memory": record})
        return {"memory": record, "summary": f"Indexed episodic memory ({category})."}

    async def get_working_context(self) -> Dict[str, Any]:
        snap = self.memory.working.snapshot()
        return {**snap, "summary": f"Working context active on '{snap['active_window']}'."}

    def _sync_user_context_markdown(self, answers: Dict[str, Any]) -> None:
        """Keep backend/config/user_context.md synchronized with the Semantic Knowledge Graph."""
        projects = self.memory.list_entities("project")
        tools = self.memory.list_entities("tool")
        goals = self.memory.list_entities("goal")
        routines = self.memory.list_routines()

        lines = [
            "# User Context Profile",
            "",
            f"> Last synchronized: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
            "",
            "## Identity & Preferences",
            f"- **Profile:** {answers.get('identity', 'Unconfigured')}",
            f"- **Deep Work / Routines Note:** {answers.get('routines', 'Unconfigured')}",
            "",
            "## Active Projects",
        ]
        if projects:
            for p in projects:
                loc = p.get("attributes", {}).get("local_path") or "unspecified path"
                lines.append(f"- **{p['name']}** — {p['description']} (`{loc}`)")
        else:
            lines.append("*(None registered yet.)*")

        lines.extend(["", "## Connected Tools & Stack"])
        if tools:
            lines.append("- " + ", ".join(t["name"] for t in tools))
        else:
            lines.append("*(None configured yet.)*")

        lines.extend(["", "## Goals"])
        if goals:
            for g in goals:
                lines.append(f"- {g['name']}")
        else:
            lines.append("*(None configured yet.)*")

        lines.extend(["", "## Daily Routines & Habits"])
        if routines:
            for r in routines:
                lines.append(f"- **{r['name']}** ({r['cadence']} @ {r['scheduled_time']}, streak: {r['streak']})")
        else:
            lines.append("*(None configured yet.)*")

        try:
            self.settings.user_context_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        except Exception:
            pass
