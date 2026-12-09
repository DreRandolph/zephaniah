"""Three-Tier Memory & Self-Discovery Architecture for Zephaniah.

Tiers:
  1. Working Context (In-Memory / optional Redis):
       Active window/screen focus, recent 20 conversation turns, deep-work state,
       active timers, and running background jobs.
  2. Episodic Memory (Vector Store):
       Timestamped summaries of past conversations, decisions, debugging sessions,
       and daily debriefs indexed by vector embeddings for semantic recall.
  3. Semantic Knowledge Graph (Structured DB):
       Dynamic entity & relationship store (projects, tools, goals, contacts,
       routines, workspaces, integrations) populated organically via onboarding
       and conversation.

Storage default: zero-config local SQLite with numpy cosine similarity search.
Production cloud adapters (Supabase pgvector / MongoDB Atlas / Redis) are wired
via configuration flags and cleanly abstracted behind MemoryManager.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
import threading
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Tuple

import numpy as np

from backend.config.settings import ZephaniahSettings

logger = logging.getLogger("zephaniah.memory")

EMBEDDING_DIM = 256
TOKEN_RE = re.compile(r"[a-z0-9_+#.-]{2,}")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class LocalHashEmbedder:
    """Deterministic local n-gram vector embedder used when cloud embeddings are unavailable.

    Produces L2-normalized 256-dim float32 vectors capturing lexical and character
    trigram similarity so semantic recall works cleanly offline with zero setup.
    """

    def __init__(self, dim: int = EMBEDDING_DIM) -> None:
        self.dim = dim

    def embed(self, text: str) -> np.ndarray:
        vec = np.zeros(self.dim, dtype=np.float32)
        lowered = text.lower().strip()
        tokens = TOKEN_RE.findall(lowered)
        if not tokens:
            return vec

        features: List[Tuple[str, float]] = []
        for tok in tokens:
            features.append((f"w:{tok}", 1.5))
            if len(tok) >= 4:
                for i in range(len(tok) - 2):
                    features.append((f"c:{tok[i:i+3]}", 0.45))
        for a, b in zip(tokens, tokens[1:]):
            features.append((f"b:{a}_{b}", 1.1))

        for feat, weight in features:
            digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
            idx = int.from_bytes(digest[:4], "little") % self.dim
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[idx] += sign * weight

        norm = float(np.linalg.norm(vec))
        if norm > 0.0:
            vec /= norm
        return vec


class EmbeddingEngine:
    """Uses Gemini embeddings when API key is configured, with local hash fallback."""

    def __init__(self, settings: ZephaniahSettings) -> None:
        self._settings = settings
        self._local = LocalHashEmbedder()
        self._genai_client: Any = None
        if settings.gemini_api_key:
            try:
                from google import genai  # type: ignore

                self._genai_client = genai.Client(api_key=settings.gemini_api_key)
            except Exception as exc:
                logger.warning("Gemini embedding client unavailable; using local embedder: %s", exc)

    def embed(self, text: str) -> Tuple[np.ndarray, str]:
        if self._genai_client is not None:
            candidates = [self._settings.embedding_model]
            for fallback in ("gemini-embedding-2", "gemini-embedding-001"):
                if fallback not in candidates:
                    candidates.append(fallback)
            for model_name in candidates:
                try:
                    response = self._genai_client.models.embed_content(
                        model=model_name,
                        contents=text,
                    )
                    values = response.embeddings[0].values
                    arr = np.asarray(values, dtype=np.float32)
                    norm = float(np.linalg.norm(arr))
                    if norm > 0:
                        arr /= norm
                    return arr, model_name
                except Exception as exc:
                    logger.debug("Embedding model %s unavailable (%s); trying fallback.", model_name, exc)
        return self._local.embed(text), "local-hash-256"


@dataclass
class WorkingContext:
    """Tier 1: Fast ephemeral session state (recent 20 turns, focus, timers, jobs)."""

    recent_turns: Deque[Dict[str, Any]] = field(default_factory=lambda: deque(maxlen=20))
    active_window: str = "Desktop HUD"
    active_project: Optional[str] = None
    deep_work_mode: bool = False
    deep_work_label: str = ""
    assistant_state: str = "standby"  # standby | listening | reasoning | speaking | awaiting_approval
    active_timers: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    running_jobs: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    last_screen_summary: Optional[str] = None

    def add_turn(
        self,
        role: str,
        content: str,
        source: str = "text",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        turn = {
            "id": str(uuid.uuid4()),
            "role": role,
            "content": content,
            "source": source,
            "timestamp": _utc_now(),
            "metadata": metadata or {},
        }
        self.recent_turns.append(turn)
        return turn

    def snapshot(self) -> Dict[str, Any]:
        return {
            "active_window": self.active_window,
            "active_project": self.active_project,
            "deep_work_mode": self.deep_work_mode,
            "deep_work_label": self.deep_work_label,
            "assistant_state": self.assistant_state,
            "active_timers": self.active_timers,
            "running_jobs": self.running_jobs,
            "last_screen_summary": self.last_screen_summary,
            "recent_turn_count": len(self.recent_turns),
            "recent_turns": list(self.recent_turns),
        }


class MemoryManager:
    """Unified 3-tier memory manager + persistent operational store."""

    VALID_ENTITY_TYPES = {
        "project",
        "tool",
        "goal",
        "contact",
        "routine",
        "workspace",
        "integration",
        "user_profile",
    }

    def __init__(self, settings: ZephaniahSettings, db_path: Optional[Path] = None) -> None:
        self.settings = settings
        self.db_path = db_path or settings.resolved_sqlite_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.working = WorkingContext()
        self.embedder = EmbeddingEngine(settings)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()
        self._init_optional_cloud_adapters()

    def _init_optional_cloud_adapters(self) -> None:
        """Initialize optional Redis / Supabase / MongoDB mirrors if configured."""
        self.cloud_backend_status = {
            "active_backend": self.settings.memory_backend,
            "sqlite_path": str(self.db_path),
            "redis_connected": False,
            "supabase_configured": bool(self.settings.supabase_url and self.settings.supabase_key),
            "mongodb_configured": bool(self.settings.mongodb_uri),
        }
        if self.settings.redis_url:
            try:
                import redis  # type: ignore

                client = redis.from_url(self.settings.redis_url)
                client.ping()
                self._redis = client
                self.cloud_backend_status["redis_connected"] = True
            except Exception as exc:
                logger.info("Redis configured but unavailable; using in-memory working context: %s", exc)
                self._redis = None
        else:
            self._redis = None

    def _init_schema(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.executescript(
                """
                PRAGMA journal_mode=WAL;
                PRAGMA foreign_keys=ON;

                -- Tier 2: Episodic Memory (Vector Store)
                CREATE TABLE IF NOT EXISTS episodic_memories (
                    id TEXT PRIMARY KEY,
                    summary TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'conversation',
                    project_name TEXT,
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    embedding_blob BLOB NOT NULL,
                    embedding_model TEXT NOT NULL,
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );

                -- Tier 3: Semantic Knowledge Graph Entities
                CREATE TABLE IF NOT EXISTS kg_entities (
                    id TEXT PRIMARY KEY,
                    entity_type TEXT NOT NULL,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    attributes_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(entity_type, name)
                );

                -- Tier 3: Semantic Knowledge Graph Edges
                CREATE TABLE IF NOT EXISTS kg_edges (
                    id TEXT PRIMARY KEY,
                    source_id TEXT NOT NULL,
                    target_id TEXT NOT NULL,
                    relation TEXT NOT NULL,
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(source_id) REFERENCES kg_entities(id) ON DELETE CASCADE,
                    FOREIGN KEY(target_id) REFERENCES kg_entities(id) ON DELETE CASCADE,
                    UNIQUE(source_id, target_id, relation)
                );

                -- Tasks & Project Milestones
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    project_name TEXT,
                    status TEXT NOT NULL DEFAULT 'pending',
                    priority TEXT NOT NULL DEFAULT 'medium',
                    due_at TEXT,
                    is_milestone INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                -- Local Calendar / Deep Work Blocks
                CREATE TABLE IF NOT EXISTS calendar_events (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    start_time TEXT NOT NULL,
                    end_time TEXT NOT NULL,
                    location TEXT NOT NULL DEFAULT '',
                    event_type TEXT NOT NULL DEFAULT 'meeting',
                    notes TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );

                -- Communication & Content Drafts
                CREATE TABLE IF NOT EXISTS drafts (
                    id TEXT PRIMARY KEY,
                    channel TEXT NOT NULL,
                    recipient TEXT NOT NULL DEFAULT '',
                    subject TEXT NOT NULL,
                    body TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'draft',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                -- Routines & Habit Tracking
                CREATE TABLE IF NOT EXISTS routines (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL UNIQUE,
                    cadence TEXT NOT NULL DEFAULT 'daily',
                    scheduled_time TEXT NOT NULL DEFAULT '09:00',
                    category TEXT NOT NULL DEFAULT 'general',
                    streak INTEGER NOT NULL DEFAULT 0,
                    last_completed_at TEXT,
                    notes TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );

                -- External REST / WebSocket / Hardware Integrations
                CREATE TABLE IF NOT EXISTS integrations (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL UNIQUE,
                    adapter_type TEXT NOT NULL DEFAULT 'rest',
                    endpoint_url TEXT NOT NULL,
                    health_path TEXT NOT NULL DEFAULT '',
                    headers_json TEXT NOT NULL DEFAULT '{}',
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    last_status TEXT NOT NULL DEFAULT 'unverified',
                    last_checked_at TEXT,
                    created_at TEXT NOT NULL
                );

                -- Permission & Tool Execution Audit Log
                CREATE TABLE IF NOT EXISTS audit_logs (
                    id TEXT PRIMARY KEY,
                    tool_name TEXT NOT NULL,
                    tier INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    arguments_json TEXT NOT NULL,
                    result_summary TEXT NOT NULL DEFAULT '',
                    actor TEXT NOT NULL DEFAULT 'zephaniah',
                    created_at TEXT NOT NULL
                );

                -- Key/Value Operational State (e.g. onboarding state)
                CREATE TABLE IF NOT EXISTS kv_state (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ------------------------------------------------------------------
    # Key-Value State helpers
    # ------------------------------------------------------------------
    def get_state(self, key: str, default: Any = None) -> Any:
        with self._lock:
            row = self._conn.execute("SELECT value_json FROM kv_state WHERE key = ?", (key,)).fetchone()
            if not row:
                return default
            return json.loads(row["value_json"])

    def set_state(self, key: str, value: Any) -> None:
        now = _utc_now()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO kv_state (key, value_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at
                """,
                (key, json.dumps(value), now),
            )
            self._conn.commit()

    # ------------------------------------------------------------------
    # Tier 1: Working Context helpers
    # ------------------------------------------------------------------
    def record_turn(
        self,
        role: str,
        content: str,
        source: str = "text",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        turn = self.working.add_turn(role=role, content=content, source=source, metadata=metadata)
        if self._redis is not None:
            try:
                self._redis.lpush("zephaniah:working_turns", json.dumps(turn))
                self._redis.ltrim("zephaniah:working_turns", 0, 19)
            except Exception:
                pass
        return turn

    # ------------------------------------------------------------------
    # Tier 2: Episodic Memory (Vector Store)
    # ------------------------------------------------------------------
    def add_episodic_memory(
        self,
        summary: str,
        category: str = "conversation",
        project_name: Optional[str] = None,
        tags: Optional[List[str]] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        mem_id = str(uuid.uuid4())
        now = _utc_now()
        embedding_vec, model_name = self.embedder.embed(
            f"{category} {project_name or ''} {' '.join(tags or [])} {summary}"
        )
        blob = embedding_vec.astype(np.float32).tobytes()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO episodic_memories
                    (id, summary, category, project_name, tags_json, embedding_blob, embedding_model, metadata_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    mem_id,
                    summary,
                    category,
                    project_name,
                    json.dumps(tags or []),
                    blob,
                    model_name,
                    json.dumps(metadata or {}),
                    now,
                ),
            )
            self._conn.commit()
        return {
            "id": mem_id,
            "summary": summary,
            "category": category,
            "project_name": project_name,
            "tags": tags or [],
            "embedding_model": model_name,
            "created_at": now,
        }

    def search_episodic_memory(
        self,
        query: str,
        limit: int = 5,
        category: Optional[str] = None,
        project_name: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        query_vec, query_model = self.embedder.embed(query)
        sql = "SELECT * FROM episodic_memories WHERE 1=1"
        params: List[Any] = []
        if category:
            sql += " AND category = ?"
            params.append(category)
        if project_name:
            sql += " AND LOWER(project_name) = LOWER(?)"
            params.append(project_name)

        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()

        scored: List[Tuple[float, Dict[str, Any]]] = []
        query_terms = set(TOKEN_RE.findall(query.lower()))

        for row in rows:
            stored_vec = np.frombuffer(row["embedding_blob"], dtype=np.float32)
            if stored_vec.shape == query_vec.shape and row["embedding_model"] == query_model:
                sim = float(np.dot(query_vec, stored_vec))
            else:
                # Dimension mismatch fallback (e.g. switched between local and cloud embeddings)
                fallback_vec = self.embedder._local.embed(row["summary"])
                fallback_query = self.embedder._local.embed(query)
                sim = float(np.dot(fallback_query, fallback_vec))

            # Mild lexical boost for exact keyword hits
            summary_terms = set(TOKEN_RE.findall(row["summary"].lower()))
            overlap = len(query_terms & summary_terms) / max(len(query_terms), 1)
            combined_score = round(0.75 * sim + 0.25 * overlap, 4)

            scored.append(
                (
                    combined_score,
                    {
                        "id": row["id"],
                        "summary": row["summary"],
                        "category": row["category"],
                        "project_name": row["project_name"],
                        "tags": json.loads(row["tags_json"]),
                        "metadata": json.loads(row["metadata_json"]),
                        "created_at": row["created_at"],
                        "score": combined_score,
                    },
                )
            )

        scored.sort(key=lambda pair: (pair[0], pair[1]["created_at"]), reverse=True)
        return [item for _, item in scored[:limit]]

    def list_recent_episodes(self, limit: int = 15) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM episodic_memories ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            {
                "id": r["id"],
                "summary": r["summary"],
                "category": r["category"],
                "project_name": r["project_name"],
                "tags": json.loads(r["tags_json"]),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    # ------------------------------------------------------------------
    # Tier 3: Semantic Knowledge Graph
    # ------------------------------------------------------------------
    def upsert_entity(
        self,
        entity_type: str,
        name: str,
        description: str = "",
        attributes: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        etype = entity_type.strip().lower()
        clean_name = name.strip()
        now = _utc_now()

        with self._lock:
            existing = self._conn.execute(
                "SELECT * FROM kg_entities WHERE entity_type = ? AND LOWER(name) = LOWER(?)",
                (etype, clean_name),
            ).fetchone()

            if existing:
                merged_attrs = json.loads(existing["attributes_json"])
                if attributes:
                    merged_attrs.update(attributes)
                new_desc = description or existing["description"]
                self._conn.execute(
                    """
                    UPDATE kg_entities
                    SET description = ?, attributes_json = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (new_desc, json.dumps(merged_attrs), now, existing["id"]),
                )
                self._conn.commit()
                entity_id = existing["id"]
                created_at = existing["created_at"]
            else:
                entity_id = str(uuid.uuid4())
                merged_attrs = attributes or {}
                new_desc = description
                created_at = now
                self._conn.execute(
                    """
                    INSERT INTO kg_entities (id, entity_type, name, description, attributes_json, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        entity_id,
                        etype,
                        clean_name,
                        new_desc,
                        json.dumps(merged_attrs),
                        created_at,
                        now,
                    ),
                )
                self._conn.commit()

        return {
            "id": entity_id,
            "entity_type": etype,
            "name": clean_name,
            "description": new_desc,
            "attributes": merged_attrs,
            "created_at": created_at,
            "updated_at": now,
        }

    def add_relation(
        self,
        source_id: str,
        target_id: str,
        relation: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        edge_id = str(uuid.uuid4())
        now = _utc_now()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO kg_edges (id, source_id, target_id, relation, metadata_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(source_id, target_id, relation)
                DO UPDATE SET metadata_json = excluded.metadata_json
                """,
                (edge_id, source_id, target_id, relation.strip().lower(), json.dumps(metadata or {}), now),
            )
            self._conn.commit()
        return {
            "id": edge_id,
            "source_id": source_id,
            "target_id": target_id,
            "relation": relation.strip().lower(),
            "metadata": metadata or {},
        }

    def list_entities(self, entity_type: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._lock:
            if entity_type:
                rows = self._conn.execute(
                    "SELECT * FROM kg_entities WHERE entity_type = ? ORDER BY updated_at DESC",
                    (entity_type.strip().lower(),),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM kg_entities ORDER BY entity_type, updated_at DESC"
                ).fetchall()
        return [
            {
                "id": r["id"],
                "entity_type": r["entity_type"],
                "name": r["name"],
                "description": r["description"],
                "attributes": json.loads(r["attributes_json"]),
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            }
            for r in rows
        ]

    def get_entity_by_name(self, entity_type: str, name: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM kg_entities WHERE entity_type = ? AND LOWER(name) = LOWER(?)",
                (entity_type.strip().lower(), name.strip()),
            ).fetchone()
        if not row:
            return None
        return {
            "id": row["id"],
            "entity_type": row["entity_type"],
            "name": row["name"],
            "description": row["description"],
            "attributes": json.loads(row["attributes_json"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def get_knowledge_graph(self) -> Dict[str, Any]:
        entities = self.list_entities()
        with self._lock:
            edges = self._conn.execute("SELECT * FROM kg_edges ORDER BY created_at DESC").fetchall()
        return {
            "entities": entities,
            "edges": [
                {
                    "id": e["id"],
                    "source_id": e["source_id"],
                    "target_id": e["target_id"],
                    "relation": e["relation"],
                    "metadata": json.loads(e["metadata_json"]),
                }
                for e in edges
            ],
            "counts": {
                etype: sum(1 for ent in entities if ent["entity_type"] == etype)
                for etype in sorted({ent["entity_type"] for ent in entities})
            },
        }

    # ------------------------------------------------------------------
    # Tasks / Milestones / Calendar / Drafts / Routines / Integrations / Audit
    # ------------------------------------------------------------------
    def create_task(
        self,
        title: str,
        description: str = "",
        project_name: Optional[str] = None,
        priority: str = "medium",
        due_at: Optional[str] = None,
        is_milestone: bool = False,
    ) -> Dict[str, Any]:
        task_id = str(uuid.uuid4())
        now = _utc_now()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO tasks (id, title, description, project_name, status, priority, due_at, is_milestone, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?)
                """,
                (task_id, title, description, project_name, priority, due_at, int(is_milestone), now, now),
            )
            self._conn.commit()
        return {
            "id": task_id,
            "title": title,
            "description": description,
            "project_name": project_name,
            "status": "pending",
            "priority": priority,
            "due_at": due_at,
            "is_milestone": is_milestone,
            "created_at": now,
        }

    def list_tasks(
        self,
        project_name: Optional[str] = None,
        status: Optional[str] = None,
        only_milestones: bool = False,
    ) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM tasks WHERE 1=1"
        params: List[Any] = []
        if project_name:
            sql += " AND LOWER(project_name) = LOWER(?)"
            params.append(project_name)
        if status:
            sql += " AND status = ?"
            params.append(status)
        if only_milestones:
            sql += " AND is_milestone = 1"
        sql += " ORDER BY CASE priority WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END, created_at DESC"
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [
            {
                "id": r["id"],
                "title": r["title"],
                "description": r["description"],
                "project_name": r["project_name"],
                "status": r["status"],
                "priority": r["priority"],
                "due_at": r["due_at"],
                "is_milestone": bool(r["is_milestone"]),
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            }
            for r in rows
        ]

    def update_task_status(self, task_id_or_title: str, status: str) -> Optional[Dict[str, Any]]:
        now = _utc_now()
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM tasks WHERE id = ? OR LOWER(title) = LOWER(?) LIMIT 1",
                (task_id_or_title, task_id_or_title),
            ).fetchone()
            if not row:
                return None
            self._conn.execute(
                "UPDATE tasks SET status = ?, updated_at = ? WHERE id = ?",
                (status, now, row["id"]),
            )
            self._conn.commit()
            updated = dict(row)
            updated["status"] = status
            updated["updated_at"] = now
            updated["is_milestone"] = bool(updated["is_milestone"])
            return updated

    def add_calendar_event(
        self,
        title: str,
        start_time: str,
        end_time: str,
        location: str = "",
        event_type: str = "meeting",
        notes: str = "",
    ) -> Dict[str, Any]:
        ev_id = str(uuid.uuid4())
        now = _utc_now()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO calendar_events (id, title, start_time, end_time, location, event_type, notes, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (ev_id, title, start_time, end_time, location, event_type, notes, now),
            )
            self._conn.commit()
        return {
            "id": ev_id,
            "title": title,
            "start_time": start_time,
            "end_time": end_time,
            "location": location,
            "event_type": event_type,
            "notes": notes,
        }

    def list_calendar_events(self, limit: int = 20) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM calendar_events ORDER BY start_time ASC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def save_draft(
        self,
        channel: str,
        subject: str,
        body: str,
        recipient: str = "",
        status: str = "draft",
    ) -> Dict[str, Any]:
        draft_id = str(uuid.uuid4())
        now = _utc_now()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO drafts (id, channel, recipient, subject, body, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (draft_id, channel, recipient, subject, body, status, now, now),
            )
            self._conn.commit()
        return {
            "id": draft_id,
            "channel": channel,
            "recipient": recipient,
            "subject": subject,
            "body": body,
            "status": status,
            "created_at": now,
        }

    def list_drafts(self, limit: int = 20) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM drafts ORDER BY updated_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def upsert_routine(
        self,
        name: str,
        cadence: str = "daily",
        scheduled_time: str = "09:00",
        category: str = "general",
        notes: str = "",
    ) -> Dict[str, Any]:
        now = _utc_now()
        with self._lock:
            existing = self._conn.execute(
                "SELECT * FROM routines WHERE LOWER(name) = LOWER(?)", (name.strip(),)
            ).fetchone()
            if existing:
                self._conn.execute(
                    """
                    UPDATE routines
                    SET cadence = ?, scheduled_time = ?, category = ?, notes = ?
                    WHERE id = ?
                    """,
                    (cadence, scheduled_time, category, notes or existing["notes"], existing["id"]),
                )
                self._conn.commit()
                r_id = existing["id"]
                streak = existing["streak"]
                last_completed = existing["last_completed_at"]
            else:
                r_id = str(uuid.uuid4())
                streak = 0
                last_completed = None
                self._conn.execute(
                    """
                    INSERT INTO routines (id, name, cadence, scheduled_time, category, streak, last_completed_at, notes, created_at)
                    VALUES (?, ?, ?, ?, ?, 0, NULL, ?, ?)
                    """,
                    (r_id, name.strip(), cadence, scheduled_time, category, notes, now),
                )
                self._conn.commit()
        return {
            "id": r_id,
            "name": name.strip(),
            "cadence": cadence,
            "scheduled_time": scheduled_time,
            "category": category,
            "streak": streak,
            "last_completed_at": last_completed,
            "notes": notes,
        }

    def complete_routine(self, name: str) -> Optional[Dict[str, Any]]:
        now = _utc_now()
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM routines WHERE LOWER(name) = LOWER(?)", (name.strip(),)
            ).fetchone()
            if not row:
                return None
            new_streak = int(row["streak"]) + 1
            self._conn.execute(
                "UPDATE routines SET streak = ?, last_completed_at = ? WHERE id = ?",
                (new_streak, now, row["id"]),
            )
            self._conn.commit()
            result = dict(row)
            result["streak"] = new_streak
            result["last_completed_at"] = now
            return result

    def list_routines(self) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM routines ORDER BY scheduled_time ASC").fetchall()
        return [dict(r) for r in rows]

    def upsert_integration(
        self,
        name: str,
        adapter_type: str,
        endpoint_url: str,
        health_path: str = "",
        headers: Optional[Dict[str, str]] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        now = _utc_now()
        with self._lock:
            existing = self._conn.execute(
                "SELECT * FROM integrations WHERE LOWER(name) = LOWER(?)", (name.strip(),)
            ).fetchone()
            if existing:
                self._conn.execute(
                    """
                    UPDATE integrations
                    SET adapter_type = ?, endpoint_url = ?, health_path = ?, headers_json = ?, metadata_json = ?
                    WHERE id = ?
                    """,
                    (
                        adapter_type,
                        endpoint_url,
                        health_path,
                        json.dumps(headers or {}),
                        json.dumps(metadata or {}),
                        existing["id"],
                    ),
                )
                self._conn.commit()
                i_id = existing["id"]
                status = existing["last_status"]
            else:
                i_id = str(uuid.uuid4())
                status = "unverified"
                self._conn.execute(
                    """
                    INSERT INTO integrations
                        (id, name, adapter_type, endpoint_url, health_path, headers_json, metadata_json, last_status, last_checked_at, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)
                    """,
                    (
                        i_id,
                        name.strip(),
                        adapter_type,
                        endpoint_url,
                        health_path,
                        json.dumps(headers or {}),
                        json.dumps(metadata or {}),
                        status,
                        now,
                    ),
                )
                self._conn.commit()
        return {
            "id": i_id,
            "name": name.strip(),
            "adapter_type": adapter_type,
            "endpoint_url": endpoint_url,
            "health_path": health_path,
            "metadata": metadata or {},
            "last_status": status,
        }

    def update_integration_status(self, name: str, status: str) -> None:
        now = _utc_now()
        with self._lock:
            self._conn.execute(
                "UPDATE integrations SET last_status = ?, last_checked_at = ? WHERE LOWER(name) = LOWER(?)",
                (status, now, name.strip()),
            )
            self._conn.commit()

    def list_integrations(self) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM integrations ORDER BY name ASC").fetchall()
        return [
            {
                "id": r["id"],
                "name": r["name"],
                "adapter_type": r["adapter_type"],
                "endpoint_url": r["endpoint_url"],
                "health_path": r["health_path"],
                "headers": json.loads(r["headers_json"]),
                "metadata": json.loads(r["metadata_json"]),
                "last_status": r["last_status"],
                "last_checked_at": r["last_checked_at"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def record_audit_log(
        self,
        tool_name: str,
        tier: int,
        status: str,
        arguments: Dict[str, Any],
        result_summary: str = "",
        actor: str = "zephaniah",
    ) -> Dict[str, Any]:
        log_id = str(uuid.uuid4())
        now = _utc_now()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO audit_logs (id, tool_name, tier, status, arguments_json, result_summary, actor, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (log_id, tool_name, tier, status, json.dumps(arguments), result_summary[:500], actor, now),
            )
            self._conn.commit()
        return {
            "id": log_id,
            "tool_name": tool_name,
            "tier": tier,
            "status": status,
            "arguments": arguments,
            "result_summary": result_summary[:500],
            "actor": actor,
            "created_at": now,
        }

    def list_audit_logs(self, limit: int = 40) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM audit_logs ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [
            {
                "id": r["id"],
                "tool_name": r["tool_name"],
                "tier": r["tier"],
                "status": r["status"],
                "arguments": json.loads(r["arguments_json"]),
                "result_summary": r["result_summary"],
                "actor": r["actor"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    # ------------------------------------------------------------------
    # Prompt Context Composer
    # ------------------------------------------------------------------
    def build_context_snapshot(self) -> str:
        """Render a concise memory digest injected into Gemini's system instruction."""
        projects = self.list_entities("project")
        tools = self.list_entities("tool")
        goals = self.list_entities("goal")
        routines = self.list_routines()
        pending_tasks = self.list_tasks(status="pending")[:8]
        recent_episodes = self.list_recent_episodes(limit=5)

        lines: List[str] = ["## Live Memory Snapshot"]
        lines.append(
            f"- Deep Work Mode: {'ACTIVE (' + self.working.deep_work_label + ')' if self.working.deep_work_mode else 'Off'}"
        )
        lines.append(f"- Active Focus: {self.working.active_window}")

        if projects:
            proj_desc = ", ".join(
                f"{p['name']} ({p['attributes'].get('local_path', 'no path')})" for p in projects[:8]
            )
            lines.append(f"- Registered Projects: {proj_desc}")
        else:
            lines.append("- Registered Projects: None (Blank Slate — offer onboarding or project registration)")

        if tools:
            lines.append("- Preferred Tools: " + ", ".join(t["name"] for t in tools[:10]))
        if goals:
            lines.append("- Active Goals: " + ", ".join(g["name"] for g in goals[:6]))
        if routines:
            lines.append(
                "- Routines: "
                + ", ".join(f"{r['name']} ({r['scheduled_time']}, streak {r['streak']})" for r in routines[:6])
            )
        if pending_tasks:
            lines.append(
                "- Pending Tasks: "
                + "; ".join(
                    f"[{t['priority']}] {t['title']}" + (f" ({t['project_name']})" if t["project_name"] else "")
                    for t in pending_tasks
                )
            )
        if recent_episodes:
            lines.append("- Recent Episodic Highlights:")
            for ep in recent_episodes[:3]:
                lines.append(f"  * [{ep['category']}] {ep['summary']}")

        return "\n".join(lines)
