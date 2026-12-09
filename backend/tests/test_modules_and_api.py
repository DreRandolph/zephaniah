"""End-to-end API, WebSocket, Modules & Proactive Daemon tests for Zephaniah."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from backend.config.settings import ZephaniahSettings
from backend.main import create_app


def _make_test_client(tmp_path: Path) -> TestClient:
    settings = ZephaniahSettings(
        sqlite_path=str(tmp_path / "api_test.db"),
        daemons_enabled=True,
        audio_enabled=False,
        allowed_workspaces_raw=str(tmp_path),
        user_context_file=str(tmp_path / "user_context.md"),
    )
    app = create_app(settings=settings, db_path=tmp_path / "api_test.db")
    return TestClient(app)


def test_health_and_blank_slate_onboarding_flow(tmp_path: Path) -> None:
    with _make_test_client(tmp_path) as client:
        health = client.get("/api/health").json()
        assert health["status"] == "online"
        assert health["assistant"] == "Zephaniah"
        assert health["tools_registered"] >= 45

        # Start 5-step onboarding via natural command
        r0 = client.post("/api/command", json={"text": "Start onboarding"}).json()
        assert r0["ok"] is True
        assert "Step 1 of 5" in r0["reply"]

        steps = [
            "Alex, Principal Systems Engineer in Seattle (PST)",
            "Zephaniah OS, Telemetry Bridge",
            "Python, FastAPI, React, GitHub, Supabase",
            "Deep work 09:00-12:00, Daily architecture review",
            "Ship Zephaniah v1.0, Automate CI telemetry",
        ]
        last_reply = ""
        for ans in steps:
            resp = client.post("/api/command", json={"text": ans}).json()
            assert resp["ok"] is True
            last_reply = resp["reply"]

        assert "Onboarding complete" in last_reply

        overview = client.get("/api/memory/overview").json()
        entity_names = {e["name"] for e in overview["knowledge_graph"]["entities"]}
        assert "Zephaniah OS" in entity_names
        assert "FastAPI" in entity_names
        assert len(overview["routines"]) >= 1


def test_tier3_voice_confirmation_and_daemons_and_websocket(tmp_path: Path) -> None:
    with _make_test_client(tmp_path) as client:
        # Register a project & upcoming off-site calendar event
        reg = client.post(
            "/api/tools/execute",
            json={
                "tool_name": "register_project",
                "arguments": {
                    "name": "Atlas Core",
                    "description": "Distributed inference engine",
                    "local_path": str(tmp_path),
                    "milestones": ["Benchmark latency"],
                },
            },
        ).json()
        assert reg["ok"] is True

        # Add an upcoming appointment in 30m at a physical location for Transit Guard
        start_soon = (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat()
        end_soon = (datetime.now(timezone.utc) + timedelta(minutes=90)).isoformat()
        client.app.state.runtime.memory.add_calendar_event(
            title="Hardware Lab Review",
            start_time=start_soon,
            end_time=end_soon,
            location="415 Mission St, San Francisco",
        )

        # Trigger Schedule & Transit Guard daemon manually
        transit = client.post("/api/daemons/schedule_transit_guard/run").json()
        assert transit["ok"] is True
        assert len(transit["warnings"]) == 1
        assert "Departure advisory" in transit["warnings"][0]

        # Trigger Daily Debrief daemon manually
        debrief = client.post("/api/daemons/daily_debrief/run").json()
        assert debrief["ok"] is True
        assert "Daily Debrief" in debrief["summary"]

        # Trigger Tier 3 gate via natural command -> confirm via voice command
        cmd = client.post(
            "/api/command",
            json={"text": "Send email to founder@example.com about launch status"},
        ).json()
        assert len(cmd["pending_approvals"]) == 1

        confirm = client.post("/api/command", json={"text": "confirm", "source": "voice"}).json()
        assert "Authorization confirmed" in confirm["reply"]
        assert len(confirm["pending_approvals"]) == 0

        # Morning briefing + inbound webhook + WebSocket history sync
        brief = client.post("/api/command", json={"text": "Give me my morning briefing"}).json()
        assert "Morning Briefing" in brief["reply"]

        wh = client.post("/api/webhooks/github_ci", json={"status": "passed", "sha": "abc1234"}).json()
        assert wh["received"] is True

        with client.websocket_connect("/ws/hud") as ws:
            sync = ws.receive_json()
            assert sync["type"] == "history_sync"
            assert len(sync["payload"]["events"]) > 0
            snap = ws.receive_json()
            assert snap["type"] == "state_snapshot"
            assert snap["payload"]["health"]["assistant"] == "Zephaniah"
            ws.send_json({"type": "wake_word", "payload": {}})
            ev = ws.receive_json()
            assert ev["type"] == "wake_word_detected"


def test_conversational_dialogue_handling(tmp_path: Path) -> None:
    with _make_test_client(tmp_path) as client:
        hi = client.post("/api/command", json={"text": "Hey Zephaniah, how are you?"}).json()
        assert hi["ok"] is True
        assert "day" in hi["reply"].lower() or "good" in hi["reply"].lower()

        tired = client.post("/api/command", json={"text": "Honestly I'm pretty tired and had a rough day"}).json()
        assert tired["ok"] is True
        assert "vent" in tired["reply"].lower() or "breather" in tired["reply"].lower()

        joke = client.post("/api/command", json={"text": "Tell me a joke"}).json()
        assert joke["ok"] is True
        assert "cache invalidation" in joke["reply"].lower()
