"""Tests for Zephaniah Smart Lighting / Kitchen Lights Integration & Google Home MCP."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, Dict, List

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.config.settings import ZephaniahSettings
from backend.core.events import EventBus
from backend.core.memory import MemoryManager
from backend.core.smart_lights import (
    BulbState,
    GoogleHomeMCPAdapter,
    HomeAssistantAdapter,
    LightScene,
    SmartLightsController,
)
from backend.main import create_app


def _make_controller(tmp_path: Path, **overrides: Any) -> tuple[SmartLightsController, EventBus, MemoryManager]:
    settings = ZephaniahSettings(
        sqlite_path=str(tmp_path / "lights.db"),
        smart_lights_enabled=True,
        smart_lights_provider="simulator",
        smart_lights_room_name="Kitchen",
        smart_lights_idle_timeout_seconds=30,
        **overrides,
    )
    memory = MemoryManager(settings=settings, db_path=tmp_path / "lights.db")
    events = EventBus()
    ctrl = SmartLightsController(settings=settings, memory=memory, events=events)
    ctrl.start()
    return ctrl, events, memory


@pytest.mark.asyncio
async def test_kitchen_lights_full_state_lifecycle_and_original_restore(tmp_path: Path) -> None:
    ctrl, events, memory = _make_controller(tmp_path)
    try:
        # Initial state: Warm White 3000K @ 80%
        initial = ctrl.status()
        assert initial["active_phase"] == "idle"
        assert initial["override_active"] is False
        assert initial["current"]["on"] is True
        assert initial["current"]["hex"] == "#FFE0B2"
        assert initial["current"]["brightness_pct"] == 80

        # 1. Wake word heard -> Royal Blue @ 25%
        await events.emit("wake_word_detected", {"source": "test"})
        st_wake = ctrl.status()
        assert st_wake["active_phase"] == "wake_word"
        assert st_wake["override_active"] is True
        assert st_wake["current"]["hex"] == "#2563EB"
        assert st_wake["current"]["brightness_pct"] == 25
        assert st_wake["original_snapshot"] is not None
        assert st_wake["original_snapshot"]["hex"] == "#FFE0B2"
        assert st_wake["original_snapshot"]["brightness_pct"] == 80

        # 2. Responding (reasoning / speaking) -> Blue <-> Purple pulse @ 45% (original snapshot preserved!)
        await events.emit("state_change", {"state": "speaking"})
        st_resp = ctrl.status()
        assert st_resp["active_phase"] == "responding"
        assert st_resp["current"]["hex"] == "#2563EB"
        assert st_resp["scenes"]["responding"]["pulse_hex"] == "#9333EA"
        assert st_resp["current"]["brightness_pct"] == 45
        assert st_resp["original_snapshot"]["hex"] == "#FFE0B2"
        assert st_resp["original_snapshot"]["brightness_pct"] == 80

        # 3. Standing by -> Emerald Green @ 25% (original snapshot STILL preserved!)
        await events.emit("state_change", {"state": "standby"})
        st_stby = ctrl.status()
        assert st_stby["active_phase"] == "standby"
        assert st_stby["current"]["hex"] == "#10B981"
        assert st_stby["current"]["brightness_pct"] == 25
        assert st_stby["original_snapshot"]["hex"] == "#FFE0B2"

        # 4. Waiting / Idle -> restores exact pre-Zephaniah setting (Warm White @ 80%)
        await events.emit("state_change", {"state": "idle"})
        st_idle = ctrl.status()
        assert st_idle["active_phase"] == "idle"
        assert st_idle["override_active"] is False
        assert st_idle["original_snapshot"] is None
        assert st_idle["current"]["on"] is True
        assert st_idle["current"]["hex"] == "#FFE0B2"
        assert st_idle["current"]["brightness_pct"] == 80
    finally:
        await ctrl.stop()
        memory.close()


@pytest.mark.asyncio
async def test_kitchen_lights_restores_off_state_when_originally_off(tmp_path: Path) -> None:
    ctrl, events, memory = _make_controller(tmp_path)
    try:
        await ctrl.update_config(
            {
                "simulator_baseline": {
                    "on": False,
                    "brightness_pct": 0,
                    "hex": "#1E2430",
                    "rgb": [30, 36, 48],
                    "color_temp_k": 3000,
                    "color_mode": "color_temp",
                }
            }
        )
        assert ctrl.status()["current"]["on"] is False

        # Wake word turns bulbs ON to Blue 25%
        await events.emit("wake_word_detected", {"source": "test"})
        assert ctrl.status()["current"]["on"] is True
        assert ctrl.status()["current"]["hex"] == "#2563EB"
        assert ctrl.status()["original_snapshot"]["on"] is False

        # Idle restores bulbs back to OFF
        await events.emit("state_change", {"state": "idle"})
        restored = ctrl.status()
        assert restored["current"]["on"] is False
        assert restored["override_active"] is False
    finally:
        await ctrl.stop()
        memory.close()


@pytest.mark.asyncio
async def test_standby_auto_idle_timeout_restores_original_lights(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctrl, events, memory = _make_controller(tmp_path)
    orig_sleep = asyncio.sleep

    async def fast_sleep(_seconds: float) -> None:
        await orig_sleep(0.03)

    monkeypatch.setattr("backend.core.smart_lights.asyncio.sleep", fast_sleep)

    try:
        await events.emit("wake_word_detected", {"source": "test"})
        await events.emit("state_change", {"state": "standby"})
        assert ctrl.status()["active_phase"] == "standby"
        assert ctrl.status()["current"]["hex"] == "#10B981"

        # Wait briefly for fast idle timer to fire and restore lights
        await orig_sleep(0.12)
        st = ctrl.status()
        assert st["active_phase"] == "idle"
        assert st["override_active"] is False
        assert st["current"]["hex"] == "#FFE0B2"
        assert st["current"]["brightness_pct"] == 80
    finally:
        await ctrl.stop()
        memory.close()


@pytest.mark.asyncio
async def test_google_home_mcp_discover_capture_apply_and_restore(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorded_calls: List[Dict[str, Any]] = []

    def _mock_handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://home.googleapis.com/mcp"
        assert request.headers["Authorization"] == "Bearer test-gh-token"
        body = json.loads(request.content.decode("utf-8"))
        tool_name = body["params"]["name"]
        args = body["params"]["arguments"]
        recorded_calls.append({"tool": tool_name, "args": args})

        if tool_name == "list_homes":
            # Test SSE (`text/event-stream`) Streamable HTTP MCP parsing
            sse_payload = json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "result": {
                        "structuredContent": {
                            "structures": [{"structureId": "struct-1", "displayName": "My Home"}]
                        }
                    },
                }
            )
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                text=f"event: message\ndata: {sse_payload}\n\n",
            )

        if tool_name == "list_home_resources":
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "result": {
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps(
                                    {
                                        "resources": [
                                            {
                                                "id": "dev-kitchen-1",
                                                "type": "LIGHT",
                                                "displayName": "Kitchen Island Light",
                                                "roomName": "Kitchen",
                                                "traits": ["OnOff", "LevelControl", "ColorControl"],
                                            },
                                            {
                                                "id": "dev-bedroom-1",
                                                "type": "LIGHT",
                                                "displayName": "Bedroom Lamp",
                                                "roomName": "Bedroom",
                                                "traits": ["OnOff", "LevelControl"],
                                            },
                                        ]
                                    }
                                ),
                            }
                        ]
                    },
                },
            )

        if tool_name == "list_home_states":
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "result": {
                        "structuredContent": {
                            "states": [
                                {
                                    "id": "dev-kitchen-1",
                                    "traits": {
                                        "OnOff": {"onOff": True},
                                        "LevelControl": {"currentLevel": 203},  # ~80%
                                        "ColorControl": {"colorTemperatureMireds": 333},  # ~3000K
                                    },
                                }
                            ]
                        }
                    },
                },
            )

        if tool_name == "run_home_actions":
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "result": {"structuredContent": {"homeActionResponses": [{"id": "dev-kitchen-1", "response": {}}]}},
                },
            )

        return httpx.Response(404)

    transport = httpx.MockTransport(_mock_handler)
    orig_client = httpx.AsyncClient

    def _patched_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = transport
        return orig_client(*args, **kwargs)

    monkeypatch.setattr("backend.core.smart_lights.httpx.AsyncClient", _patched_client)

    adapter = GoogleHomeMCPAdapter()
    config: Dict[str, Any] = {
        "room_name": "Kitchen",
        "transition_seconds": 0.6,
        "google_home_mcp": {
            "endpoint_url": "https://home.googleapis.com/mcp",
            "access_token": "test-gh-token",
            "structure_id": "",
            "device_ids": [],
            "device_metadata": {},
        },
    }

    disc = await adapter.discover(config)
    assert disc["ok"] is True
    assert disc["structure_id"] == "struct-1"
    assert disc["matched_device_ids"] == ["dev-kitchen-1"]

    config["google_home_mcp"]["structure_id"] = disc["structure_id"]
    config["google_home_mcp"]["device_ids"] = disc["matched_device_ids"]
    config["google_home_mcp"]["device_metadata"] = {"dev-kitchen-1": {"type": "LIGHT"}}

    snap = await adapter.capture_state(config)
    assert snap is not None
    assert snap.on is True
    assert snap.brightness_pct == 80
    assert snap.color_mode == "color_temp"
    assert snap.color_temp_k in range(2990, 3015)

    # Apply Wake Word Blue 25%
    res_apply = await adapter.apply_scene(config, LightScene("Wake", "#2563EB", 25), "wake_word")
    assert res_apply["ok"] is True
    action_call = recorded_calls[-1]
    assert action_call["tool"] == "run_home_actions"
    cmds = [a["command"] for a in action_call["args"]["homeActionRequests"]]
    assert cmds == ["OnOff.On", "LevelControl.MoveToLevelWithOnOff", "ColorControl.MoveToHueAndSaturation"]
    lvl_param = action_call["args"]["homeActionRequests"][1]["parameters"]["level"]
    assert 62 <= lvl_param <= 65  # 25% of 254

    # Restore original Warm White 3000K 80%
    res_restore = await adapter.restore_state(config, snap)
    assert res_restore["ok"] is True
    restore_call = recorded_calls[-1]
    restore_cmds = [a["command"] for a in restore_call["args"]["homeActionRequests"]]
    assert restore_cmds == ["OnOff.On", "LevelControl.MoveToLevelWithOnOff", "ColorControl.MoveToColorTemperature"]


@pytest.mark.asyncio
async def test_home_assistant_adapter_capture_apply_and_restore(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: List[tuple[str, str, Any]] = []

    def _ha_handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body = json.loads(request.content.decode("utf-8")) if request.content else None
        calls.append((request.method, path, body))
        if request.method == "GET" and path == "/api/states/light.kitchen_lights":
            return httpx.Response(
                200,
                json={
                    "entity_id": "light.kitchen_lights",
                    "state": "on",
                    "attributes": {"brightness": 204, "color_temp_kelvin": 2700, "friendly_name": "Kitchen Lights"},
                },
            )
        return httpx.Response(200, json=[])

    transport = httpx.MockTransport(_ha_handler)
    orig_client = httpx.AsyncClient

    def _patched_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = transport
        return orig_client(*args, **kwargs)

    monkeypatch.setattr("backend.core.smart_lights.httpx.AsyncClient", _patched_client)

    adapter = HomeAssistantAdapter()
    cfg = {
        "room_name": "Kitchen",
        "transition_seconds": 0.6,
        "home_assistant": {
            "base_url": "http://ha.local:8123",
            "token": "ha-token-123",
            "entity_ids": ["light.kitchen_lights"],
        },
    }

    snap = await adapter.capture_state(cfg)
    assert snap is not None
    assert snap.on is True
    assert snap.brightness_pct == 80
    assert snap.color_temp_k == 2700

    res = await adapter.apply_scene(cfg, LightScene("Responding", "#14B8A6", 45), "responding")
    assert res["ok"] is True
    method, path, body = calls[-1]
    assert method == "POST" and path == "/api/services/light/turn_on"
    assert body["rgb_color"] == [20, 184, 166]
    assert body["brightness_pct"] == 45

    rest = await adapter.restore_state(cfg, snap)
    assert rest["ok"] is True
    _, rpath, rbody = calls[-1]
    assert rpath == "/api/services/light/turn_on"
    assert rbody["brightness"] == 204
    assert rbody["color_temp_kelvin"] == 2700


def test_smart_lights_rest_api_websocket_and_natural_language(tmp_path: Path) -> None:
    settings = ZephaniahSettings(
        sqlite_path=str(tmp_path / "lights_api.db"),
        daemons_enabled=False,
        audio_enabled=False,
        allowed_workspaces_raw=str(tmp_path),
        user_context_file=str(tmp_path / "user_context.md"),
    )
    app = create_app(settings=settings, db_path=tmp_path / "lights_api.db")

    with TestClient(app) as client:
        st = client.get("/api/smart-lights/status").json()
        assert st["room_name"] == "Kitchen"
        assert st["scenes"]["wake_word"]["hex"] == "#2563EB"
        assert st["scenes"]["wake_word"]["brightness_pct"] == 25
        assert st["scenes"]["responding"]["hex"] == "#2563EB"
        assert st["scenes"]["responding"]["pulse_hex"] == "#9333EA"
        assert st["scenes"]["responding"]["brightness_pct"] == 45
        assert st["scenes"]["standby"]["hex"] == "#10B981"
        assert st["scenes"]["standby"]["brightness_pct"] == 25

        # Save Google Home OAuth Client ID + Secret and verify secret redaction
        upd = client.put(
            "/api/smart-lights/config",
            json={
                "config": {
                    "google_home_mcp": {
                        "client_id": "123456.apps.googleusercontent.com",
                        "client_secret": "GOCSPX-super-secret-value",
                    }
                }
            },
        ).json()
        assert upd["ok"] is True
        redacted_secret = upd["status"]["config"]["google_home_mcp"]["client_secret"]
        assert "super-secret" not in redacted_secret
        assert "••••" in redacted_secret

        auth_info = client.get("/api/smart-lights/google-home/auth-url").json()
        assert auth_info["ok"] is True
        assert "https://accounts.google.com/o/oauth2/v2/auth" in auth_info["auth_url"]
        assert "home.platform.v2" in auth_info["auth_url"]

        # Preview Wake -> Respond -> Standby -> Restore via REST API
        p1 = client.post("/api/smart-lights/preview", json={"phase": "wake_word"}).json()
        assert p1["status"]["current"]["hex"] == "#2563EB"
        assert p1["status"]["current"]["brightness_pct"] == 25

        p2 = client.post("/api/smart-lights/preview", json={"phase": "responding"}).json()
        assert p2["status"]["current"]["hex"] == "#2563EB"
        assert p2["status"]["current"]["brightness_pct"] == 45

        p3 = client.post("/api/smart-lights/preview", json={"phase": "standby"}).json()
        assert p3["status"]["current"]["hex"] == "#10B981"
        assert p3["status"]["current"]["brightness_pct"] == 25

        pr = client.post("/api/smart-lights/restore").json()
        assert pr["status"]["active_phase"] == "idle"
        assert pr["status"]["current"]["hex"] == "#FFE0B2"
        assert pr["status"]["current"]["brightness_pct"] == 80

        # Natural language kitchen lights control
        nl = client.post("/api/command", json={"text": "Check kitchen lights status"}).json()
        assert nl["ok"] is True
        assert "kitchen" in nl["reply"].lower()


@pytest.mark.asyncio
async def test_blank_client_draft_does_not_wipe_stored_oauth_tokens(tmp_path: Path) -> None:
    ctrl, _events, memory = _make_controller(tmp_path)
    try:
        # Simulate Google Home OAuth callback storing fresh access & refresh tokens
        await ctrl.save_google_home_tokens(
            access_token="ya29.real-access-token",
            refresh_token="1//real-refresh-token",
            token_expires_at=9999999999.0,
        )

        # Simulate stale open SettingsModal sending empty strings & token_expires_at=0 on Discover/Save
        await ctrl.update_config(
            {
                "provider": "google_home_mcp",
                "room_name": "Kitchen",
                "google_home_mcp": {
                    "client_id": "12345.apps.googleusercontent.com",
                    "client_secret": "",
                    "access_token": "",
                    "refresh_token": "",
                    "token_expires_at": 0,
                    "device_metadata": {},
                },
            }
        )

        raw_cfg = ctrl.get_config(redacted=False)
        assert raw_cfg["google_home_mcp"]["access_token"] == "ya29.real-access-token"
        assert raw_cfg["google_home_mcp"]["refresh_token"] == "1//real-refresh-token"
        assert raw_cfg["google_home_mcp"]["token_expires_at"] == 9999999999.0

        redacted = ctrl.get_config(redacted=True)
        assert redacted["_secrets_set"]["google_home_mcp.access_token"] is True
        assert redacted["_secrets_set"]["google_home_mcp.refresh_token"] is True
    finally:
        await ctrl.stop()
        memory.close()


def test_aidot_rgbw_signed_int32_roundtrip_and_rsa_encrypt() -> None:
    from backend.core.aidot_client import (
        decode_aidot_rgbw,
        encode_aidot_rgbw,
        rsa_encrypt_aidot_password,
    )

    # Royal Blue (#2563EB), Vivid Teal (#14B8A6), Emerald (#10B981), High-Red (#FF0000 -> negative int32)
    for rgb in [(37, 99, 235), (20, 184, 166), (16, 185, 129), (255, 0, 0), (128, 64, 32)]:
        packed = encode_aidot_rgbw(*rgb, 0)
        assert -2147483648 <= packed <= 2147483647
        r, g, b, w = decode_aidot_rgbw(packed)
        assert (r, g, b, w) == (*rgb, 0)

    assert encode_aidot_rgbw(255, 0, 0, 0) == -16777216

    encrypted = rsa_encrypt_aidot_password("super-secret-pass")
    assert isinstance(encrypted, str) and len(encrypted) > 100
    assert "super-secret" not in encrypted


@pytest.mark.asyncio
async def test_aidot_cloud_discover_shared_homes_capture_apply_and_restore(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.core.aidot_client import encode_aidot_rgbw

    mqtt_publishes: List[Dict[str, Any]] = []

    def _mock_aidot_http(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/v35/users/loginWithFreeVerification"):
            body = json.loads(request.content.decode("utf-8"))
            assert body["username"] == "dre@example.com"
            assert body["countryKey"] == "region:United States"
            assert body["password"] != "my-aidot-pass"  # must be RSA encrypted
            return httpx.Response(
                200,
                json={
                    "id": "usr-999",
                    "accessToken": "aidot-access-xyz",
                    "refreshToken": "aidot-refresh-xyz",
                },
            )
        if url.endswith("/v35/houses"):
            assert request.headers["Token"] == "aidot-access-xyz"
            return httpx.Response(
                200,
                json=[
                    {"id": "house-1", "name": "My Home", "isOwner": True, "rooms": [{"id": "rm-k", "name": "Kitchen"}]},
                    {"id": "house-2", "name": "Shared Condo", "isOwner": False, "rooms": [{"id": "rm-b", "name": "Bedroom"}]},
                ],
            )
        if "/v35/devices?houseId=house-1" in url:
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "bulb-kitchen-1",
                        "name": "Kitchen Overhead",
                        "type": "light",
                        "modelId": "LK.light.A001855",
                        "productId": "prod-rgbw",
                        "houseId": "house-1",
                        "roomId": "rm-k",
                        "online": True,
                        "password": "bulb-secret-pwd-1",
                        "aesKey": ["0123456789abcdef"],
                        "properties": {
                            "OnOff": "1",
                            "Dimming": "80",
                            "CCT": "3000",
                            "RGBW": "0",
                            "lastNotifyCctRgbw": "CCT",
                            "ipAddress": "192.168.1.44",
                        },
                    },
                    {
                        "id": "bulb-kitchen-2",
                        "name": "Kitchen Island",
                        "type": "light",
                        "modelId": "LK.light.A001855",
                        "productId": "prod-rgbw",
                        "houseId": "house-1",
                        "roomId": "rm-k",
                        "online": True,
                        "password": "bulb-secret-pwd-2",
                        "aesKey": ["fedcba9876543210"],
                        "properties": {
                            "OnOff": "0",
                            "Dimming": "50",
                            "CCT": "2700",
                            "lastNotifyCctRgbw": "CCT",
                        },
                    },
                    {
                        "id": "cam-porch-1",
                        "name": "Kitchen Window Cam",
                        "type": "ipc",
                        "modelId": "LK.IPC.A001513",
                        "houseId": "house-1",
                        "roomId": "rm-k",
                        "online": True,
                    },
                ],
            )
        if "/v35/devices?houseId=house-2" in url:
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "bulb-shared-1",
                        "name": "Bedroom Lamp",
                        "type": "light",
                        "modelId": "LK.light.A001855",
                        "productId": "prod-rgbw",
                        "houseId": "house-2",
                        "roomId": "rm-b",
                        "online": True,
                        "properties": {"OnOff": "1", "Dimming": "40", "CCT": "2700"},
                    }
                ],
            )
        if "/v35/products/" in url:
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "prod-rgbw",
                        "serviceModules": [
                            {"identity": "control.light.rgbw"},
                            {"identity": "control.light.cct", "properties": [{"minValue": 1800, "maxValue": 6500}]},
                        ],
                    }
                ],
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(_mock_aidot_http)
    orig_client = httpx.AsyncClient

    def _patched_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = transport
        return orig_client(*args, **kwargs)

    monkeypatch.setattr("backend.core.aidot_client.httpx.AsyncClient", _patched_client)

    ctrl, events, memory = _make_controller(tmp_path)

    async def _fake_cloud_set_attr(
        _aidot_cfg: Dict[str, Any],
        device_id: str,
        _device_meta: Dict[str, Any],
        attr: Dict[str, Any],
        *,
        ack_timeout: float = 1.2,
    ) -> tuple[bool, str | None]:
        mqtt_publishes.append({"device_id": device_id, "attr": dict(attr)})
        return True, None

    monkeypatch.setattr(ctrl._aidot.client, "send_cloud_set_attr", _fake_cloud_set_attr)

    try:
        await ctrl.update_config(
            {
                "provider": "aidot",
                "room_name": "Kitchen",
                "aidot": {
                    "username": "dre@example.com",
                    "password": "my-aidot-pass",
                    "country_code": "US",
                    "transport": "cloud",
                },
            }
        )

        # 1. Discover lights across both owned AND shared homes (camera excluded)
        disc = await ctrl.discover_devices()
        assert disc["ok"] is True
        assert disc["houses_count"] == 2
        discovered_ids = {d["id"] for d in disc["devices"]}
        assert discovered_ids == {"bulb-kitchen-1", "bulb-kitchen-2", "bulb-shared-1"}
        assert "cam-porch-1" not in discovered_ids
        assert disc["matched_device_ids"] == ["bulb-kitchen-1", "bulb-kitchen-2"]
        assert "device_metadata" not in disc  # must not leak per-bulb keys in discovery payload

        # Client-redacted config must hide account password, access token, and per-bulb LAN keys
        redacted = ctrl.get_config(redacted=True)
        assert redacted["_secrets_set"]["aidot.password"] is True
        assert redacted["_secrets_set"]["aidot.access_token"] is True
        assert "my-aidot-pass" not in redacted["aidot"]["password"]
        assert "password" not in redacted["aidot"]["device_metadata"]["bulb-kitchen-1"]
        assert "aes_key" not in redacted["aidot"]["device_metadata"]["bulb-kitchen-1"]
        assert redacted["aidot"]["device_ids"] == ["bulb-kitchen-1", "bulb-kitchen-2"]

        # 2. Wake word -> Royal Blue (#2563EB) @ 25% on both Kitchen bulbs
        await events.emit("wake_word_detected", {"source": "test"})
        wake_cmds = {m["device_id"]: m["attr"] for m in mqtt_publishes[-2:]}
        expected_blue = encode_aidot_rgbw(37, 99, 235, 0)
        assert wake_cmds["bulb-kitchen-1"] == {"OnOff": 1, "Dimming": 25, "RGBW": expected_blue}
        assert wake_cmds["bulb-kitchen-2"] == {"OnOff": 1, "Dimming": 25, "RGBW": expected_blue}

        # 3. Responding -> Blue <-> Purple pulse starting at Royal Blue (#2563EB) @ 45%
        await events.emit("state_change", {"state": "speaking"})
        resp_cmds = {m["device_id"]: m["attr"] for m in mqtt_publishes[-2:]}
        assert resp_cmds["bulb-kitchen-1"] == {"OnOff": 1, "Dimming": 45, "RGBW": expected_blue}

        # 4. Standby -> Emerald Green (#10B981) @ 25%
        await events.emit("state_change", {"state": "standby"})
        stby_cmds = {m["device_id"]: m["attr"] for m in mqtt_publishes[-2:]}
        expected_emerald = encode_aidot_rgbw(16, 185, 129, 0)
        assert stby_cmds["bulb-kitchen-1"] == {"OnOff": 1, "Dimming": 25, "RGBW": expected_emerald}

        # 5. Idle -> restores bulb-kitchen-1 to Warm White 3000K @ 80% AND bulb-kitchen-2 back to OFF!
        await events.emit("state_change", {"state": "idle"})
        rest_cmds = {m["device_id"]: m["attr"] for m in mqtt_publishes[-2:]}
        assert rest_cmds["bulb-kitchen-1"] == {"OnOff": 1, "Dimming": 80, "CCT": 3000}
        assert rest_cmds["bulb-kitchen-2"] == {"OnOff": 0}
        assert ctrl.status()["override_active"] is False
    finally:
        await ctrl.stop()
        memory.close()


@pytest.mark.asyncio
async def test_aidot_secret_preservation_and_credential_change_invalidation(tmp_path: Path) -> None:
    ctrl, _events, memory = _make_controller(tmp_path)
    try:
        await ctrl.update_config(
            {
                "provider": "aidot",
                "aidot": {
                    "username": "user1@example.com",
                    "password": "password-one",
                    "country_code": "US",
                },
            }
        )
        ctrl._persist_aidot_session(
            {
                "access_token": "tok-1",
                "refresh_token": "ref-1",
                "user_id": "uid-1",
                "region": "us",
            }
        )

        # Updating unrelated settings with blank/masked password keeps existing password + tokens
        await ctrl.update_config(
            {
                "room_name": "Kitchen Island",
                "aidot": {
                    "username": "user1@example.com",
                    "password": "",
                    "access_token": "",
                    "device_ids": ["b1"],
                },
            }
        )
        raw = ctrl.get_config(redacted=False)
        assert raw["aidot"]["password"] == "password-one"
        assert raw["aidot"]["access_token"] == "tok-1"
        assert raw["aidot"]["user_id"] == "uid-1"

        # Explicitly switching account username invalidates cached tokens so next call logs in fresh
        await ctrl.update_config(
            {
                "aidot": {
                    "username": "shared-home@example.com",
                    "password": "password-two",
                }
            }
        )
        raw2 = ctrl.get_config(redacted=False)
        assert raw2["aidot"]["password"] == "password-two"
        assert raw2["aidot"]["access_token"] == ""
        assert raw2["aidot"]["refresh_token"] == ""
        assert raw2["aidot"]["user_id"] == ""
    finally:
        await ctrl.stop()
        memory.close()


@pytest.mark.asyncio
async def test_responding_blue_purple_smooth_pulse_and_legacy_migration(tmp_path: Path) -> None:
    from backend.core.smart_lights import interpolate_hex

    # Verify smooth midpoint interpolation between Blue (#2563EB) and Purple (#9333EA)
    assert interpolate_hex("#2563EB", "#9333EA", 0.0) == "#2563EB"
    assert interpolate_hex("#2563EB", "#9333EA", 1.0) == "#9333EA"
    mid = interpolate_hex("#2563EB", "#9333EA", 0.5)
    assert mid == "#5C4BEA"

    ctrl, events, memory = _make_controller(tmp_path)
    try:
        # Legacy persisted Vivid Teal responding scene should auto-upgrade to Blue <-> Purple pulse
        await ctrl.update_config(
            {
                "scenes": {
                    "responding": {
                        "label": "Responding · Vivid Teal",
                        "hex": "#14B8A6",
                        "brightness_pct": 45,
                    }
                }
            }
        )
        migrated = ctrl.status()["scenes"]["responding"]
        assert migrated["hex"] == "#2563EB"
        assert migrated["pulse_hex"] == "#9333EA"

        # Trigger responding and verify smooth pulse shifts color away from pure start blue toward purple
        await events.emit("state_change", {"state": "speaking"})
        await asyncio.sleep(0.55)
        st_pulsing = ctrl.status()
        assert st_pulsing["active_phase"] == "responding"
        assert st_pulsing["current"]["hex"] != "#2563EB"
        assert st_pulsing["current"]["brightness_pct"] == 45

        # Transitioning to idle cancels pulse cleanly and restores original baseline
        await events.emit("state_change", {"state": "idle"})
        assert ctrl._pulse_task is None
        assert ctrl.status()["current"]["hex"] == "#FFE0B2"
    finally:
        await ctrl.stop()
        memory.close()


def test_farewell_utterances_automatically_progress_to_idle_and_restore_lights(tmp_path: Path) -> None:
    from backend.core.live_session import is_farewell_utterance

    for phrase in [
        "bye",
        "Bye bye!",
        "goodbye Zephaniah",
        "see you later",
        "Thanks, see you later!",
        "see ya",
        "goodnight",
        "alright, talk to you later",
        "that's all for now",
        "ok I'm done",
        "stand down",
    ]:
        assert is_farewell_utterance(phrase) is True, f"Expected farewell: {phrase!r}"

    for phrase in [
        "stand by",
        "buy some groceries",
        "remind me later to email Bob",
        "can we bypass this check?",
        "hello Zephaniah",
    ]:
        assert is_farewell_utterance(phrase) is False, f"False positive farewell: {phrase!r}"

    settings = ZephaniahSettings(
        sqlite_path=str(tmp_path / "farewell.db"),
        daemons_enabled=False,
        audio_enabled=False,
        allowed_workspaces_raw=str(tmp_path),
        user_context_file=str(tmp_path / "user_context.md"),
    )
    app = create_app(settings=settings, db_path=tmp_path / "farewell.db")

    with TestClient(app) as client:
        # Activate lights via wake word
        wake = client.post("/api/smart-lights/preview", json={"phase": "wake_word"}).json()
        assert wake["status"]["override_active"] is True
        assert wake["status"]["current"]["hex"] == "#2563EB"

        # Saying "see you later" returns farewell=True, progresses straight to idle, and restores original lights!
        res = client.post("/api/command", json={"text": "See you later"}).json()
        assert res["ok"] is True
        assert res["farewell"] is True
        assert "see you later" in res["reply"].lower() or "standing down" in res["reply"].lower()

        health = client.get("/api/health").json()
        assert health["memory"]["working_context"]["assistant_state"] == "idle"
        assert health["smart_lights"]["active_phase"] == "idle"
        assert health["smart_lights"]["override_active"] is False
        assert health["smart_lights"]["current"]["hex"] == "#FFE0B2"
        assert health["smart_lights"]["current"]["brightness_pct"] == 80



