"""Tests for Zephaniah Three-Tier Memory & Self-Discovery Architecture."""

from pathlib import Path

from backend.config.settings import ZephaniahSettings
from backend.core.memory import MemoryManager


def test_working_context_ring_buffer(tmp_path: Path) -> None:
    settings = ZephaniahSettings(sqlite_path=str(tmp_path / "mem.db"))
    mem = MemoryManager(settings=settings, db_path=tmp_path / "mem.db")
    try:
        for i in range(25):
            mem.record_turn(role="user", content=f"Turn {i}")
        snap = mem.working.snapshot()
        assert snap["recent_turn_count"] == 20
        assert snap["recent_turns"][0]["content"] == "Turn 5"
        assert snap["recent_turns"][-1]["content"] == "Turn 24"
    finally:
        mem.close()


def test_episodic_memory_semantic_recall(tmp_path: Path) -> None:
    settings = ZephaniahSettings(sqlite_path=str(tmp_path / "mem.db"))
    mem = MemoryManager(settings=settings, db_path=tmp_path / "mem.db")
    try:
        mem.add_episodic_memory(
            summary="Debugged PostgreSQL pgvector cosine similarity index latency on Zephaniah memory service.",
            category="debugging",
            project_name="Zephaniah",
            tags=["postgres", "pgvector", "performance"],
        )
        mem.add_episodic_memory(
            summary="Booked dentist appointment for Tuesday afternoon near downtown.",
            category="schedule",
            tags=["personal"],
        )
        hits = mem.search_episodic_memory("pgvector index latency debugging", limit=2)
        assert len(hits) == 2
        assert "pgvector" in hits[0]["summary"]
        assert hits[0]["score"] > hits[1]["score"]
    finally:
        mem.close()


def test_semantic_knowledge_graph_entities_and_edges(tmp_path: Path) -> None:
    settings = ZephaniahSettings(sqlite_path=str(tmp_path / "mem.db"))
    mem = MemoryManager(settings=settings, db_path=tmp_path / "mem.db")
    try:
        proj = mem.upsert_entity(
            "project",
            "Orion Telemetry",
            description="Edge sensor telemetry dashboard",
            attributes={"local_path": "/tmp/orion"},
        )
        tool = mem.upsert_entity("tool", "FastAPI", description="Async Python API framework")
        mem.add_relation(proj["id"], tool["id"], "uses_tool")

        # Upsert updates attributes cleanly without duplicating
        updated = mem.upsert_entity(
            "project",
            "Orion Telemetry",
            attributes={"status": "production"},
        )
        assert updated["id"] == proj["id"]
        assert updated["attributes"]["local_path"] == "/tmp/orion"
        assert updated["attributes"]["status"] == "production"

        graph = mem.get_knowledge_graph()
        assert graph["counts"]["project"] == 1
        assert graph["counts"]["tool"] == 1
        assert len(graph["edges"]) == 1
        assert graph["edges"][0]["relation"] == "uses_tool"

        snapshot = mem.build_context_snapshot()
        assert "Orion Telemetry" in snapshot
        assert "FastAPI" in snapshot
    finally:
        mem.close()
