"""Smart Lighting Controller & Multi-Provider Bridge for Zephaniah.

Maps Zephaniah's live operational states to ambient room lighting (default: Kitchen Lights):
  - Wake word heard (`listening`)        -> Royal Blue (#2563EB) @ 25% brightness
  - Responding (`reasoning`, `speaking`) -> Smooth Blue ↔ Purple pulse (#2563EB ↔ #9333EA) @ 45% brightness
  - Standing by (`standby`)              -> Emerald Green (#10B981) @ 25% brightness
  - Waiting / Idle (`idle`)              -> Restores the exact pre-Zephaniah light settings

Supports pluggable providers:
  - `simulator`       Zero-config virtual Kitchen Lights with live HUD preview & editable baseline
  - `aidot`           Direct AiDot / Linkind / OREiN smart bulbs (Cloud MQTT + Local LAN TCP:10000, free)
  - `google_home_mcp` Official Google Home MCP Server (`https://home.googleapis.com/mcp`) via OAuth 2.0
  - `home_assistant`  Home Assistant REST API (`/api/states`, `/api/services/light/*`)
  - `philips_hue`     Philips Hue Bridge local REST API
  - `govee`           Govee Open API v1
  - `lifx`            LIFX HTTP API v1
  - `wiz`             WiZ local LAN UDP (`getPilot` / `setPilot`, port 38899)
  - `webhook`         Generic HTTP webhook for IFTTT, Make, Node-RED, Homebridge, or custom bridges
"""

from __future__ import annotations

import asyncio
import colorsys
import json
import logging
import math
import socket
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlencode

import httpx

from backend.config.settings import ZephaniahSettings
from backend.core.aidot_client import (
    AiDotAuthError,
    AiDotCloudClient,
    AiDotError,
    encode_aidot_rgbw,
)
from backend.core.events import EventBus
from backend.core.memory import MemoryManager

logger = logging.getLogger("zephaniah.smart_lights")

GOOGLE_HOME_MCP_URL = "https://home.googleapis.com/mcp"
GOOGLE_HOME_OAUTH_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_HOME_OAUTH_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_HOME_OAUTH_SCOPE = "https://www.googleapis.com/auth/home.platform.v2"

SUPPORTED_PROVIDERS: Tuple[str, ...] = (
    "simulator",
    "aidot",
    "google_home_mcp",
    "home_assistant",
    "philips_hue",
    "govee",
    "lifx",
    "wiz",
    "webhook",
)


# ---------------------------------------------------------------------------
# Color Conversion Utilities
# ---------------------------------------------------------------------------
def clamp_int(value: Any, low: int, high: int, default: int) -> int:
    try:
        num = int(round(float(value)))
        return max(low, min(high, num))
    except (TypeError, ValueError):
        return default


def normalize_hex(hex_color: str, fallback: str = "#FFFFFF") -> str:
    raw = (hex_color or "").strip().lstrip("#")
    if len(raw) == 3:
        raw = "".join(ch * 2 for ch in raw)
    if len(raw) != 6:
        return fallback.upper()
    try:
        int(raw, 16)
        return f"#{raw.upper()}"
    except ValueError:
        return fallback.upper()


def hex_to_rgb(hex_color: str) -> Tuple[int, int, int]:
    clean = normalize_hex(hex_color).lstrip("#")
    return int(clean[0:2], 16), int(clean[2:4], 16), int(clean[4:6], 16)


def rgb_to_hex(rgb: Tuple[int, int, int]) -> str:
    r, g, b = (clamp_int(c, 0, 255, 255) for c in rgb)
    return f"#{r:02X}{g:02X}{b:02X}"


def rgb_to_hsv_degrees(rgb: Tuple[int, int, int]) -> Tuple[float, float, float]:
    r, g, b = rgb[0] / 255.0, rgb[1] / 255.0, rgb[2] / 255.0
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    return round(h * 360.0, 2), round(s * 100.0, 2), round(v * 100.0, 2)


def hsv_degrees_to_rgb(hue_deg: float, sat_pct: float, val_pct: float = 100.0) -> Tuple[int, int, int]:
    h = (float(hue_deg) % 360.0) / 360.0
    s = max(0.0, min(1.0, float(sat_pct) / 100.0))
    v = max(0.0, min(1.0, float(val_pct) / 100.0))
    r, g, b = colorsys.hsv_to_rgb(h, s, v)
    return int(round(r * 255)), int(round(g * 255)), int(round(b * 255))


def rgb_to_hue_xy(rgb: Tuple[int, int, int]) -> Tuple[float, float]:
    """Convert sRGB (0..255) to Philips Hue CIE 1931 xy chromaticity."""
    def _gamma(c: float) -> float:
        return ((c + 0.055) / 1.055) ** 2.4 if c > 0.04045 else c / 12.92

    r, g, b = _gamma(rgb[0] / 255.0), _gamma(rgb[1] / 255.0), _gamma(rgb[2] / 255.0)
    x = r * 0.664511 + g * 0.154324 + b * 0.162028
    y = r * 0.283881 + g * 0.668433 + b * 0.047685
    z = r * 0.000088 + g * 0.072310 + b * 0.986039
    total = x + y + z
    if total <= 0:
        return 0.3127, 0.3290
    return round(x / total, 4), round(y / total, 4)


def kelvin_to_hex(kelvin: int) -> str:
    """Approximate color temperature (1800K-6500K) to display hex for HUD preview."""
    k = max(1800, min(7000, kelvin))
    if k <= 2400:
        return "#FFBE73"
    if k <= 3200:
        return "#FFE0B2"
    if k <= 4200:
        return "#FFF1D6"
    if k <= 5200:
        return "#FAF8F2"
    return "#EBF4FF"


def interpolate_hex(hex_a: str, hex_b: str, mix: float) -> str:
    """Smoothly blend two hex colors where mix=0.0 is hex_a and mix=1.0 is hex_b."""
    m = max(0.0, min(1.0, float(mix)))
    r1, g1, b1 = hex_to_rgb(hex_a)
    r2, g2, b2 = hex_to_rgb(hex_b)
    return rgb_to_hex(
        (
            int(round(r1 + (r2 - r1) * m)),
            int(round(g1 + (g2 - g1) * m)),
            int(round(b1 + (b2 - b1) * m)),
        )
    )


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------
@dataclass
class LightScene:
    """Target visual preset for a Zephaniah assistant phase."""

    label: str
    hex: str
    brightness_pct: int
    pulse_hex: Optional[str] = None
    pulse_period_seconds: float = 3.6

    def to_dict(self) -> Dict[str, Any]:
        hex_norm = normalize_hex(self.hex)
        rgb = hex_to_rgb(hex_norm)
        hue, sat, _ = rgb_to_hsv_degrees(rgb)
        out: Dict[str, Any] = {
            "label": self.label,
            "hex": hex_norm,
            "rgb": list(rgb),
            "hue": hue,
            "saturation": sat,
            "brightness_pct": clamp_int(self.brightness_pct, 1, 100, 25),
        }
        if self.pulse_hex:
            pulse_norm = normalize_hex(self.pulse_hex, hex_norm)
            out["pulse_hex"] = pulse_norm
            out["pulse_period_seconds"] = max(1.2, min(12.0, float(self.pulse_period_seconds or 3.6)))
        else:
            out["pulse_hex"] = None
        return out


@dataclass
class BulbState:
    """Normalized physical/virtual bulb state used for capture & exact restoration."""

    on: bool = True
    brightness_pct: int = 80
    hex: str = "#FFE0B2"
    rgb: List[int] = field(default_factory=lambda: [255, 224, 178])
    color_temp_k: Optional[int] = 3000
    color_mode: str = "color_temp"  # color_temp | rgb | hs | xy
    raw_provider_states: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "on": bool(self.on),
            "brightness_pct": clamp_int(self.brightness_pct, 0, 100, 80),
            "hex": normalize_hex(self.hex, "#FFE0B2"),
            "rgb": [clamp_int(c, 0, 255, 255) for c in (self.rgb or [255, 224, 178])[:3]],
            "color_temp_k": self.color_temp_k,
            "color_mode": self.color_mode,
            "raw_provider_states": self.raw_provider_states,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "BulbState":
        if not isinstance(data, dict):
            return cls()
        hex_val = normalize_hex(str(data.get("hex") or "#FFE0B2"), "#FFE0B2")
        rgb_raw = data.get("rgb")
        if isinstance(rgb_raw, (list, tuple)) and len(rgb_raw) == 3:
            rgb_val = [clamp_int(c, 0, 255, 255) for c in rgb_raw]
        else:
            rgb_val = list(hex_to_rgb(hex_val))
        return cls(
            on=bool(data.get("on", True)),
            brightness_pct=clamp_int(data.get("brightness_pct", 80), 0, 100, 80),
            hex=hex_val,
            rgb=rgb_val,
            color_temp_k=int(data["color_temp_k"]) if data.get("color_temp_k") else None,
            color_mode=str(data.get("color_mode") or "color_temp"),
            raw_provider_states=dict(data.get("raw_provider_states") or {}),
        )


def default_scenes() -> Dict[str, Dict[str, Any]]:
    return {
        "wake_word": LightScene("Wake Word · Royal Blue", "#2563EB", 25).to_dict(),
        "responding": LightScene(
            "Responding · Blue ↔ Purple",
            "#2563EB",
            45,
            pulse_hex="#9333EA",
            pulse_period_seconds=3.6,
        ).to_dict(),
        "standby": LightScene("Standby · Emerald Green", "#10B981", 25).to_dict(),
    }


def default_config_from_settings(settings: ZephaniahSettings) -> Dict[str, Any]:
    """Build default smart-lights config hydrated from .env / ZephaniahSettings."""
    provider = (settings.smart_lights_provider or "simulator").strip().lower()
    if provider not in SUPPORTED_PROVIDERS:
        provider = "simulator"

    return {
        "enabled": bool(settings.smart_lights_enabled),
        "provider": provider,
        "room_name": settings.smart_lights_room_name or "Kitchen",
        "idle_timeout_seconds": clamp_int(settings.smart_lights_idle_timeout_seconds, 5, 600, 30),
        "restore_on_mute": True,
        "transition_seconds": 0.6,
        "scenes": default_scenes(),
        "simulator_baseline": BulbState(
            on=True,
            brightness_pct=80,
            hex="#FFE0B2",
            rgb=[255, 224, 178],
            color_temp_k=3000,
            color_mode="color_temp",
        ).to_dict(),
        "aidot": {
            "username": settings.aidot_username or "",
            "password": settings.aidot_password or "",
            "country_code": (settings.aidot_country or "US").strip().upper() or "US",
            "transport": (settings.aidot_transport or "cloud").strip().lower() or "cloud",
            "device_ids": [
                d.strip()
                for d in (settings.aidot_device_ids or "").split(",")
                if d.strip()
            ],
            "access_token": "",
            "refresh_token": "",
            "user_id": "",
            "region": "",
            "terminal_id": "",
            "mqtt_session_id": "",
            "device_metadata": {},
        },
        "google_home_mcp": {
            "endpoint_url": settings.google_home_mcp_url or GOOGLE_HOME_MCP_URL,
            "client_id": settings.google_home_oauth_client_id or "",
            "client_secret": settings.google_home_oauth_client_secret or "",
            "access_token": settings.google_home_oauth_access_token or "",
            "refresh_token": settings.google_home_oauth_refresh_token or "",
            "structure_id": settings.google_home_structure_id or "",
            "device_ids": [
                d.strip()
                for d in (settings.google_home_device_ids or "").split(",")
                if d.strip()
            ],
            "device_metadata": {},
            "token_expires_at": 0,
        },
        "home_assistant": {
            "base_url": settings.home_assistant_url or "",
            "token": settings.home_assistant_token or "",
            "entity_ids": [
                e.strip()
                for e in (settings.home_assistant_entity_ids or "light.kitchen_lights").split(",")
                if e.strip()
            ],
        },
        "philips_hue": {
            "bridge_ip": settings.philips_hue_bridge_ip or "",
            "app_key": settings.philips_hue_app_key or "",
            "target_type": "group",  # group | light
            "target_ids": [
                t.strip()
                for t in (settings.philips_hue_target_ids or "1").split(",")
                if t.strip()
            ],
        },
        "govee": {
            "api_key": settings.govee_api_key or "",
            "devices": [],  # list of {"sku": "...", "device": "...", "name": "..."}
        },
        "lifx": {
            "api_token": settings.lifx_api_token or "",
            "selector": settings.lifx_selector or "group:Kitchen",
        },
        "wiz": {
            "bulb_ips": [
                ip.strip()
                for ip in (settings.wiz_bulb_ips or "").split(",")
                if ip.strip()
            ],
        },
        "webhook": {
            "url": settings.smart_lights_webhook_url or "",
            "auth_header": settings.smart_lights_webhook_auth_header or "",
        },
    }


def _redact_secret(val: str) -> str:
    clean = (val or "").strip()
    if not clean:
        return ""
    if len(clean) <= 8:
        return "••••••••"
    return f"{clean[:4]}••••{clean[-4:]}"


SECRET_CONFIG_PATHS = (
    ("aidot", "password"),
    ("aidot", "access_token"),
    ("aidot", "refresh_token"),
    ("google_home_mcp", "client_secret"),
    ("google_home_mcp", "access_token"),
    ("google_home_mcp", "refresh_token"),
    ("home_assistant", "token"),
    ("philips_hue", "app_key"),
    ("govee", "api_key"),
    ("lifx", "api_token"),
    ("webhook", "auth_header"),
)
SECRET_CONFIG_PATH_SET = set(SECRET_CONFIG_PATHS)


def redact_config_for_client(config: Dict[str, Any]) -> Dict[str, Any]:
    """Return a client-safe copy indicating whether secrets are set without leaking raw tokens."""
    copy = json.loads(json.dumps(config))
    configured_secrets: Dict[str, bool] = {}
    for section, key in SECRET_CONFIG_PATHS:
        sec_obj = copy.get(section)
        if isinstance(sec_obj, dict):
            raw = str(sec_obj.get(key) or "")
            configured_secrets[f"{section}.{key}"] = bool(raw.strip())
            sec_obj[key] = _redact_secret(raw) if raw.strip() else ""
    # Never leak per-bulb LAN passwords or AES keys to the HUD
    aidot_sec = copy.get("aidot")
    if isinstance(aidot_sec, dict) and isinstance(aidot_sec.get("device_metadata"), dict):
        sanitized_meta: Dict[str, Any] = {}
        for dev_id, meta in aidot_sec["device_metadata"].items():
            if isinstance(meta, dict):
                sanitized_meta[dev_id] = {
                    k: v
                    for k, v in meta.items()
                    if k not in ("password", "aes_key")
                }
        aidot_sec["device_metadata"] = sanitized_meta
    copy["_secrets_set"] = configured_secrets
    return copy


def _merge_config(existing: Dict[str, Any], patch: Dict[str, Any]) -> Dict[str, Any]:
    """Deep-merge incoming config updates while preserving existing secrets if masked/blank."""
    merged = json.loads(json.dumps(existing))

    # Detect explicit AiDot account credential change before merging so stale tokens are cleared
    aidot_creds_changed = False
    if isinstance(patch.get("aidot"), dict) and isinstance(existing.get("aidot"), dict):
        p_ai = patch["aidot"]
        e_ai = existing["aidot"]
        if "username" in p_ai and str(p_ai.get("username") or "").strip() != str(e_ai.get("username") or "").strip():
            aidot_creds_changed = True
        if (
            "country_code" in p_ai
            and str(p_ai.get("country_code") or "").strip().upper()
            != str(e_ai.get("country_code") or "").strip().upper()
        ):
            aidot_creds_changed = True
        p_pwd = p_ai.get("password")
        if (
            isinstance(p_pwd, str)
            and p_pwd.strip()
            and "••••" not in p_pwd
            and p_pwd != str(e_ai.get("password") or "")
        ):
            aidot_creds_changed = True

    _SERVER_MANAGED_NONEMPTY = {
        ("google_home_mcp", "token_expires_at"),
        ("google_home_mcp", "device_metadata"),
        ("aidot", "user_id"),
        ("aidot", "region"),
        ("aidot", "terminal_id"),
        ("aidot", "mqtt_session_id"),
        ("aidot", "device_metadata"),
    }

    for key, val in patch.items():
        if key == "_secrets_set":
            continue
        if isinstance(val, dict) and isinstance(merged.get(key), dict):
            for sub_k, sub_v in val.items():
                # Preserve existing secret if client sent a redacted mask or empty string
                if (key, sub_k) in SECRET_CONFIG_PATH_SET:
                    if sub_v is None or (
                        isinstance(sub_v, str)
                        and (not sub_v.strip() or "••••" in sub_v)
                    ):
                        continue
                elif isinstance(sub_v, str) and "••••" in sub_v:
                    continue
                # Never let stale client drafts wipe server-managed session/discovery metadata
                if (key, sub_k) in _SERVER_MANAGED_NONEMPTY:
                    if not sub_v and merged[key].get(sub_k):
                        continue
                if isinstance(sub_v, dict) and isinstance(merged[key].get(sub_k), dict):
                    merged[key][sub_k].update(sub_v)
                else:
                    merged[key][sub_k] = sub_v
        else:
            merged[key] = val

    # Clear cached AiDot session tokens when the user explicitly changed login credentials
    if aidot_creds_changed and isinstance(merged.get("aidot"), dict):
        p_ai = patch.get("aidot") or {}
        if not (isinstance(p_ai.get("access_token"), str) and p_ai["access_token"].strip() and "••••" not in p_ai["access_token"]):
            merged["aidot"]["access_token"] = ""
            merged["aidot"]["refresh_token"] = ""
            merged["aidot"]["user_id"] = ""
            merged["aidot"]["region"] = ""

    # Normalize AiDot fields
    if isinstance(merged.get("aidot"), dict):
        ai = merged["aidot"]
        ai["country_code"] = str(ai.get("country_code") or "US").strip().upper() or "US"
        transport = str(ai.get("transport") or "cloud").strip().lower()
        ai["transport"] = transport if transport in ("cloud", "auto", "lan") else "cloud"
        if isinstance(ai.get("device_ids"), str):
            ai["device_ids"] = [d.strip() for d in ai["device_ids"].split(",") if d.strip()]

    # Validate & normalize key fields
    prov = str(merged.get("provider") or "simulator").strip().lower()
    merged["provider"] = prov if prov in SUPPORTED_PROVIDERS else "simulator"
    merged["enabled"] = bool(merged.get("enabled", True))
    merged["room_name"] = str(merged.get("room_name") or "Kitchen").strip() or "Kitchen"
    merged["idle_timeout_seconds"] = clamp_int(merged.get("idle_timeout_seconds", 30), 5, 600, 30)
    merged["restore_on_mute"] = bool(merged.get("restore_on_mute", True))
    merged["transition_seconds"] = max(0.0, min(5.0, float(merged.get("transition_seconds", 0.6))))

    # Ensure all three named scenes exist & have normalized hex/rgb/hsv/brightness
    base_scenes = default_scenes()
    raw_scenes = merged.get("scenes") if isinstance(merged.get("scenes"), dict) else {}
    norm_scenes: Dict[str, Dict[str, Any]] = {}
    for scene_key, default_scene in base_scenes.items():
        candidate = raw_scenes.get(scene_key) if isinstance(raw_scenes.get(scene_key), dict) else {}
        cand_hex = normalize_hex(str(candidate.get("hex") or default_scene["hex"]), default_scene["hex"])
        cand_label = str(candidate.get("label") or default_scene["label"])
        cand_pulse = candidate.get("pulse_hex") if "pulse_hex" in candidate else default_scene.get("pulse_hex")

        # Auto-migrate untouched legacy Teal responding default to the new smooth Blue <-> Purple pulse
        if (
            scene_key == "responding"
            and cand_hex == "#14B8A6"
            and "teal" in cand_label.lower()
        ):
            cand_hex = default_scene["hex"]
            cand_label = default_scene["label"]
            cand_pulse = default_scene.get("pulse_hex")

        norm_scenes[scene_key] = LightScene(
            label=cand_label,
            hex=cand_hex,
            brightness_pct=clamp_int(
                candidate.get("brightness_pct", default_scene["brightness_pct"]),
                1,
                100,
                default_scene["brightness_pct"],
            ),
            pulse_hex=normalize_hex(str(cand_pulse), cand_hex) if cand_pulse else None,
            pulse_period_seconds=float(
                candidate.get("pulse_period_seconds") or default_scene.get("pulse_period_seconds") or 3.6
            ),
        ).to_dict()
    merged["scenes"] = norm_scenes

    if isinstance(merged.get("simulator_baseline"), dict):
        merged["simulator_baseline"] = BulbState.from_dict(merged["simulator_baseline"]).to_dict()

    return merged


# ---------------------------------------------------------------------------
# Provider Adapters
# ---------------------------------------------------------------------------
class LightProviderAdapter:
    """Base contract for every smart-light backend adapter."""

    name: str = "base"

    async def discover(self, config: Dict[str, Any]) -> Dict[str, Any]:
        return {"ok": True, "provider": self.name, "devices": [], "summary": "Discovery not required."}

    async def capture_state(self, config: Dict[str, Any]) -> Optional[BulbState]:
        return None

    async def apply_scene(self, config: Dict[str, Any], scene: LightScene, phase: str) -> Dict[str, Any]:
        raise NotImplementedError

    async def restore_state(self, config: Dict[str, Any], original: BulbState) -> Dict[str, Any]:
        raise NotImplementedError


class SimulatorAdapter(LightProviderAdapter):
    """Virtual Kitchen Lights adapter for instant testing & visual HUD feedback."""

    name = "simulator"

    def __init__(self) -> None:
        self._current: Optional[BulbState] = None

    def get_current(self, config: Dict[str, Any]) -> BulbState:
        if self._current is None:
            self._current = BulbState.from_dict(config.get("simulator_baseline") or {})
        return self._current

    def set_baseline(self, baseline: BulbState, *, reset_current: bool = False) -> None:
        if reset_current or self._current is None:
            self._current = BulbState.from_dict(baseline.to_dict())

    async def discover(self, config: Dict[str, Any]) -> Dict[str, Any]:
        room = config.get("room_name", "Kitchen")
        return {
            "ok": True,
            "provider": self.name,
            "devices": [
                {"id": "sim.kitchen_island", "name": f"{room} Island Bulb", "room": room, "online": True},
                {"id": "sim.kitchen_overhead", "name": f"{room} Overhead Bulb", "room": room, "online": True},
            ],
            "summary": f"Simulated 2 color smart bulbs in {room}.",
        }

    async def capture_state(self, config: Dict[str, Any]) -> Optional[BulbState]:
        return BulbState.from_dict(self.get_current(config).to_dict())

    async def apply_scene(self, config: Dict[str, Any], scene: LightScene, phase: str) -> Dict[str, Any]:
        rgb = list(hex_to_rgb(scene.hex))
        self._current = BulbState(
            on=True,
            brightness_pct=clamp_int(scene.brightness_pct, 1, 100, 25),
            hex=normalize_hex(scene.hex),
            rgb=rgb,
            color_temp_k=None,
            color_mode="rgb",
        )
        return {
            "ok": True,
            "provider": self.name,
            "phase": phase,
            "applied": self._current.to_dict(),
            "summary": f"[Simulator] {config.get('room_name', 'Kitchen')} lights -> {scene.hex} @ {scene.brightness_pct}%.",
        }

    async def restore_state(self, config: Dict[str, Any], original: BulbState) -> Dict[str, Any]:
        self._current = BulbState.from_dict(original.to_dict())
        desc = (
            f"{self._current.hex} @ {self._current.brightness_pct}%"
            if self._current.on
            else "OFF"
        )
        return {
            "ok": True,
            "provider": self.name,
            "restored": self._current.to_dict(),
            "summary": f"[Simulator] Restored {config.get('room_name', 'Kitchen')} lights to original ({desc}).",
        }


class GoogleHomeMCPAdapter(LightProviderAdapter):
    """Official Google Home MCP Server client (Streamable HTTP JSON-RPC 2.0)."""

    name = "google_home_mcp"

    def __init__(self, on_token_refreshed: Optional[Callable[[str, float], None]] = None) -> None:
        self._rpc_id = 0
        self._on_token_refreshed = on_token_refreshed

    @staticmethod
    def build_oauth_authorize_url(
        client_id: str,
        redirect_uri: str,
        state: str = "zephaniah-google-home",
    ) -> str:
        params = {
            "client_id": client_id.strip(),
            "redirect_uri": redirect_uri.strip(),
            "response_type": "code",
            "scope": GOOGLE_HOME_OAUTH_SCOPE,
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
        }
        return f"{GOOGLE_HOME_OAUTH_AUTH_URL}?{urlencode(params)}"

    @staticmethod
    async def exchange_oauth_code(
        client_id: str,
        client_secret: str,
        code: str,
        redirect_uri: str,
    ) -> Dict[str, Any]:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                GOOGLE_HOME_OAUTH_TOKEN_URL,
                data={
                    "client_id": client_id.strip(),
                    "client_secret": client_secret.strip(),
                    "code": code.strip(),
                    "redirect_uri": redirect_uri.strip(),
                    "grant_type": "authorization_code",
                },
            )
            data = resp.json() if resp.content else {}
            if not resp.is_success or "access_token" not in data:
                return {
                    "ok": False,
                    "error": data.get("error_description") or data.get("error") or f"HTTP {resp.status_code}",
                }
            expires_in = int(data.get("expires_in", 3600))
            return {
                "ok": True,
                "access_token": data["access_token"],
                "refresh_token": data.get("refresh_token", ""),
                "token_expires_at": time.time() + max(60, expires_in - 60),
            }

    async def _ensure_access_token(self, gh: Dict[str, Any]) -> str:
        token = str(gh.get("access_token") or "").strip()
        expires_at = float(gh.get("token_expires_at") or 0)
        refresh_token = str(gh.get("refresh_token") or "").strip()
        client_id = str(gh.get("client_id") or "").strip()
        client_secret = str(gh.get("client_secret") or "").strip()

        needs_refresh = (not token) or (expires_at > 0 and time.time() >= expires_at)
        if needs_refresh and refresh_token and client_id and client_secret:
            async with httpx.AsyncClient(timeout=12.0) as client:
                resp = await client.post(
                    GOOGLE_HOME_OAUTH_TOKEN_URL,
                    data={
                        "client_id": client_id,
                        "client_secret": client_secret,
                        "refresh_token": refresh_token,
                        "grant_type": "refresh_token",
                    },
                )
                if resp.is_success:
                    data = resp.json()
                    new_token = str(data.get("access_token") or "").strip()
                    if new_token:
                        new_exp = time.time() + max(60, int(data.get("expires_in", 3600)) - 60)
                        gh["access_token"] = new_token
                        gh["token_expires_at"] = new_exp
                        if self._on_token_refreshed:
                            self._on_token_refreshed(new_token, new_exp)
                        return new_token
        return token

    @staticmethod
    def _parse_mcp_response(resp: httpx.Response) -> Dict[str, Any]:
        """Parse either JSON or Streamable HTTP SSE (`text/event-stream`) MCP responses."""
        content_type = (resp.headers.get("content-type") or "").lower()
        body_text = resp.text.strip()
        rpc_obj: Dict[str, Any] = {}

        if "text/event-stream" in content_type or body_text.startswith("data:"):
            # Extract last JSON data payload in the SSE stream
            for line in body_text.splitlines():
                line = line.strip()
                if line.startswith("data:"):
                    chunk = line[len("data:") :].strip()
                    if chunk and chunk != "[DONE]":
                        try:
                            rpc_obj = json.loads(chunk)
                        except json.JSONDecodeError:
                            continue
        else:
            rpc_obj = resp.json() if body_text else {}

        if "error" in rpc_obj:
            err = rpc_obj["error"]
            msg = err.get("message") if isinstance(err, dict) else str(err)
            return {"ok": False, "error": msg}

        result = rpc_obj.get("result")
        if not isinstance(result, dict):
            return {"ok": True, "data": rpc_obj}

        if result.get("isError"):
            content_items = result.get("content") or []
            err_text = " ".join(
                str(item.get("text", "")) for item in content_items if isinstance(item, dict)
            ).strip()
            return {"ok": False, "error": err_text or "Google Home MCP tool returned an error."}

        if isinstance(result.get("structuredContent"), dict):
            return {"ok": True, "data": result["structuredContent"]}

        content_items = result.get("content") or []
        for item in content_items:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                text = item["text"].strip()
                try:
                    return {"ok": True, "data": json.loads(text)}
                except json.JSONDecodeError:
                    return {"ok": True, "data": {"text": text}}
        return {"ok": True, "data": result}

    async def _call_tool(
        self,
        config: Dict[str, Any],
        tool_name: str,
        arguments: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        gh = config.get("google_home_mcp") or {}
        endpoint = str(gh.get("endpoint_url") or GOOGLE_HOME_MCP_URL).strip()
        token = await self._ensure_access_token(gh)
        if not token:
            return {
                "ok": False,
                "error": "Google Home MCP OAuth access token is not configured. Sign in via Settings -> Kitchen Lights.",
            }

        self._rpc_id += 1
        payload = {
            "jsonrpc": "2.0",
            "id": self._rpc_id,
            "method": "tools/call",
            "params": {
                "name": tool_name,
                "arguments": arguments or {},
            },
        }
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        try:
            async with httpx.AsyncClient(timeout=12.0) as client:
                resp = await client.post(endpoint, headers=headers, json=payload)
            if resp.status_code == 401:
                return {"ok": False, "error": "Google Home OAuth token expired or unauthorized (HTTP 401)."}
            if not resp.is_success:
                return {"ok": False, "error": f"Google Home MCP HTTP {resp.status_code}: {resp.text[:240]}"}
            return self._parse_mcp_response(resp)
        except Exception as exc:
            return {"ok": False, "error": f"Google Home MCP request failed: {exc}"}

    @staticmethod
    def _extract_devices_from_resources(data: Dict[str, Any], room_filter: str) -> List[Dict[str, Any]]:
        """Normalize Google Home `list_home_resources` payloads into light device records."""
        raw_items: List[Dict[str, Any]] = []
        for key in ("resources", "devices", "homeResources", "items"):
            val = data.get(key)
            if isinstance(val, list):
                raw_items.extend([x for x in val if isinstance(x, dict)])

        room_lookup: Dict[str, str] = {}
        for item in raw_items:
            rtype = str(item.get("type") or item.get("resourceType") or "").lower()
            if "room" in rtype or "area" in rtype:
                rid = str(item.get("id") or item.get("resourceId") or "")
                rname = str(item.get("displayName") or item.get("name") or "")
                if rid and rname:
                    room_lookup[rid] = rname

        devices: List[Dict[str, Any]] = []
        needle = room_filter.strip().lower()
        for item in raw_items:
            res_id = str(item.get("id") or item.get("resourceId") or "").strip()
            if not res_id:
                continue
            res_type = str(item.get("type") or item.get("deviceType") or item.get("resourceType") or "DEVICE")
            name = str(item.get("displayName") or item.get("name") or res_id)
            room_id = str(item.get("roomId") or item.get("parentId") or "")
            room_name = str(item.get("roomName") or item.get("room") or room_lookup.get(room_id, ""))
            traits = item.get("traits") or item.get("supportedTraits") or []
            commands = item.get("commands") or item.get("commandDefinitions") or []
            blob = f"{name} {room_name} {res_type} {json.dumps(traits)}".lower()
            is_light = any(
                tok in blob
                for tok in ("light", "bulb", "lamp", "colorcontrol", "levelcontrol", "dimmable")
            )
            if not is_light:
                continue
            matches_room = bool(needle and (needle in name.lower() or needle in room_name.lower()))
            devices.append(
                {
                    "id": res_id,
                    "type": res_type,
                    "name": name,
                    "room": room_name or "Unassigned",
                    "matches_room": matches_room,
                    "traits": traits,
                    "commands": commands,
                }
            )
        return devices

    async def discover(self, config: Dict[str, Any]) -> Dict[str, Any]:
        gh = config.get("google_home_mcp") or {}
        structure_id = str(gh.get("structure_id") or "").strip()
        homes: List[Dict[str, Any]] = []

        homes_res = await self._call_tool(config, "list_homes", {})
        if not homes_res.get("ok"):
            return {"ok": False, "provider": self.name, "error": homes_res.get("error"), "devices": []}

        structures = (homes_res.get("data") or {}).get("structures") or []
        for s in structures:
            if isinstance(s, dict):
                homes.append(
                    {
                        "structureId": str(s.get("structureId") or s.get("id") or ""),
                        "displayName": str(s.get("displayName") or s.get("name") or "Home"),
                    }
                )
        if not structure_id and homes:
            structure_id = homes[0]["structureId"]

        res_args: Dict[str, Any] = {}
        if structure_id:
            res_args["structureId"] = structure_id
        resources_res = await self._call_tool(config, "list_home_resources", res_args)
        if not resources_res.get("ok"):
            return {
                "ok": False,
                "provider": self.name,
                "homes": homes,
                "structure_id": structure_id,
                "error": resources_res.get("error"),
                "devices": [],
            }

        room_name = str(config.get("room_name") or "Kitchen")
        devices = self._extract_devices_from_resources(resources_res.get("data") or {}, room_name)
        matched = [d for d in devices if d.get("matches_room")]
        return {
            "ok": True,
            "provider": self.name,
            "homes": homes,
            "structure_id": structure_id,
            "devices": devices,
            "matched_device_ids": [d["id"] for d in matched],
            "summary": f"Found {len(devices)} light(s) in Google Home ({len(matched)} matching '{room_name}').",
        }

    def _resolve_target_devices(self, config: Dict[str, Any]) -> List[Dict[str, Any]]:
        gh = config.get("google_home_mcp") or {}
        ids = [str(d).strip() for d in (gh.get("device_ids") or []) if str(d).strip()]
        meta = gh.get("device_metadata") if isinstance(gh.get("device_metadata"), dict) else {}
        return [
            {
                "id": dev_id,
                "type": str((meta.get(dev_id) or {}).get("type") or "DEVICE"),
                "commands": (meta.get(dev_id) or {}).get("commands") or [],
            }
            for dev_id in ids
        ]

    async def capture_state(self, config: Dict[str, Any]) -> Optional[BulbState]:
        gh = config.get("google_home_mcp") or {}
        targets = self._resolve_target_devices(config)
        if not targets:
            return None
        args: Dict[str, Any] = {"resourceIds": [t["id"] for t in targets]}
        if gh.get("structure_id"):
            args["structureId"] = gh["structure_id"]
        res = await self._call_tool(config, "list_home_states", args)
        if not res.get("ok"):
            logger.warning("Google Home MCP capture_state failed: %s", res.get("error"))
            return None

        data = res.get("data") or {}
        states = data.get("states") or data.get("homeStates") or data.get("resources") or []
        raw_map: Dict[str, Any] = {}
        first_on = True
        first_bri = 80
        first_hex = "#FFE0B2"
        first_rgb = [255, 224, 178]
        first_kelvin: Optional[int] = 3000
        first_mode = "color_temp"

        for idx, entry in enumerate(states if isinstance(states, list) else []):
            if not isinstance(entry, dict):
                continue
            dev_id = str(entry.get("id") or entry.get("resourceId") or targets[min(idx, len(targets) - 1)]["id"])
            traits = entry.get("traits") or entry.get("state") or entry
            raw_map[dev_id] = traits
            if idx == 0 and isinstance(traits, dict):
                on_trait = traits.get("OnOff") or traits.get("onOff") or {}
                if isinstance(on_trait, dict) and "onOff" in on_trait:
                    first_on = bool(on_trait["onOff"])
                elif "on" in traits:
                    first_on = bool(traits["on"])

                lvl_trait = (
                    traits.get("LevelControl")
                    or traits.get("ExtendedLevelControl")
                    or traits.get("levelControl")
                    or {}
                )
                if isinstance(lvl_trait, dict):
                    raw_lvl = lvl_trait.get("currentLevel", lvl_trait.get("level"))
                    if raw_lvl is not None:
                        val = float(raw_lvl)
                        # Matter LevelControl uses 0..254; percentage uses 0..100
                        first_bri = clamp_int(round((val / 254.0) * 100.0) if val > 100 else val, 0, 100, 80)

                col_trait = (
                    traits.get("ColorControl")
                    or traits.get("ExtendedColorControl")
                    or traits.get("colorControl")
                    or {}
                )
                if isinstance(col_trait, dict):
                    if "currentHue" in col_trait and "currentSaturation" in col_trait:
                        hue_deg = (float(col_trait["currentHue"]) / 254.0) * 360.0
                        sat_pct = (float(col_trait["currentSaturation"]) / 254.0) * 100.0
                        rgb = hsv_degrees_to_rgb(hue_deg, sat_pct, 100.0)
                        first_rgb = list(rgb)
                        first_hex = rgb_to_hex(rgb)
                        first_kelvin = None
                        first_mode = "hs"
                    elif "colorTemperatureMireds" in col_trait and col_trait["colorTemperatureMireds"]:
                        mireds = float(col_trait["colorTemperatureMireds"])
                        first_kelvin = clamp_int(1_000_000.0 / max(100.0, mireds), 1800, 6500, 3000)
                        first_hex = kelvin_to_hex(first_kelvin)
                        first_rgb = list(hex_to_rgb(first_hex))
                        first_mode = "color_temp"

        return BulbState(
            on=first_on,
            brightness_pct=first_bri,
            hex=first_hex,
            rgb=first_rgb,
            color_temp_k=first_kelvin,
            color_mode=first_mode,
            raw_provider_states=raw_map,
        )

    @staticmethod
    def _build_light_actions(
        targets: List[Dict[str, Any]],
        *,
        on: bool,
        brightness_pct: int,
        rgb: Tuple[int, int, int],
        color_temp_k: Optional[int] = None,
        transition_seconds: float = 0.6,
    ) -> List[Dict[str, Any]]:
        actions: List[Dict[str, Any]] = []
        transition_tenths = clamp_int(transition_seconds * 10, 0, 50, 6)
        matter_level = clamp_int(round((brightness_pct / 100.0) * 254.0), 1, 254, 64)
        hue_deg, sat_pct, _ = rgb_to_hsv_degrees(rgb)
        matter_hue = clamp_int(round((hue_deg / 360.0) * 254.0), 0, 254, 0)
        matter_sat = clamp_int(round((sat_pct / 100.0) * 254.0), 0, 254, 254)

        for target in targets:
            dev_id = target["id"]
            dev_type = target.get("type") or "DEVICE"
            if not on:
                actions.append(
                    {
                        "id": dev_id,
                        "type": dev_type,
                        "command": "OnOff.Off",
                        "parameters": {},
                    }
                )
                continue

            actions.append(
                {
                    "id": dev_id,
                    "type": dev_type,
                    "command": "OnOff.On",
                    "parameters": {},
                }
            )
            actions.append(
                {
                    "id": dev_id,
                    "type": dev_type,
                    "command": "LevelControl.MoveToLevelWithOnOff",
                    "parameters": {
                        "level": matter_level,
                        "transitionTime": transition_tenths,
                    },
                }
            )
            if color_temp_k:
                mireds = clamp_int(1_000_000.0 / max(1800, min(6500, color_temp_k)), 153, 555, 333)
                actions.append(
                    {
                        "id": dev_id,
                        "type": dev_type,
                        "command": "ColorControl.MoveToColorTemperature",
                        "parameters": {
                            "colorTemperatureMireds": mireds,
                            "transitionTime": transition_tenths,
                        },
                    }
                )
            else:
                actions.append(
                    {
                        "id": dev_id,
                        "type": dev_type,
                        "command": "ColorControl.MoveToHueAndSaturation",
                        "parameters": {
                            "hue": matter_hue,
                            "saturation": matter_sat,
                            "transitionTime": transition_tenths,
                        },
                    }
                )
        return actions

    async def apply_scene(self, config: Dict[str, Any], scene: LightScene, phase: str) -> Dict[str, Any]:
        gh = config.get("google_home_mcp") or {}
        targets = self._resolve_target_devices(config)
        if not targets:
            return {
                "ok": False,
                "provider": self.name,
                "error": "No Google Home Kitchen light device IDs configured. Run Discover Lights in Settings.",
            }
        rgb = hex_to_rgb(scene.hex)
        actions = self._build_light_actions(
            targets,
            on=True,
            brightness_pct=scene.brightness_pct,
            rgb=rgb,
            color_temp_k=None,
            transition_seconds=float(config.get("transition_seconds", 0.6)),
        )
        args: Dict[str, Any] = {"homeActionRequests": actions}
        if gh.get("structure_id"):
            args["structureId"] = gh["structure_id"]
        res = await self._call_tool(config, "run_home_actions", args)
        return {
            "ok": bool(res.get("ok")),
            "provider": self.name,
            "phase": phase,
            "error": res.get("error"),
            "response": res.get("data"),
            "summary": (
                f"[Google Home MCP] Set {len(targets)} light(s) to {scene.hex} @ {scene.brightness_pct}%."
                if res.get("ok")
                else f"[Google Home MCP] Error: {res.get('error')}"
            ),
        }

    async def restore_state(self, config: Dict[str, Any], original: BulbState) -> Dict[str, Any]:
        gh = config.get("google_home_mcp") or {}
        targets = self._resolve_target_devices(config)
        if not targets:
            return {"ok": False, "provider": self.name, "error": "No Google Home light device IDs configured."}

        rgb = (original.rgb[0], original.rgb[1], original.rgb[2])
        actions = self._build_light_actions(
            targets,
            on=original.on,
            brightness_pct=max(1, original.brightness_pct),
            rgb=rgb,
            color_temp_k=original.color_temp_k if original.color_mode == "color_temp" else None,
            transition_seconds=float(config.get("transition_seconds", 0.6)),
        )
        args: Dict[str, Any] = {"homeActionRequests": actions}
        if gh.get("structure_id"):
            args["structureId"] = gh["structure_id"]
        res = await self._call_tool(config, "run_home_actions", args)
        return {
            "ok": bool(res.get("ok")),
            "provider": self.name,
            "error": res.get("error"),
            "summary": (
                f"[Google Home MCP] Restored {len(targets)} light(s) to original settings."
                if res.get("ok")
                else f"[Google Home MCP] Restore failed: {res.get('error')}"
            ),
        }


class HomeAssistantAdapter(LightProviderAdapter):
    """Home Assistant REST API adapter with per-entity exact state snapshot & restore."""

    name = "home_assistant"

    @staticmethod
    def _headers(ha: Dict[str, Any]) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {str(ha.get('token') or '').strip()}",
            "Content-Type": "application/json",
        }

    async def discover(self, config: Dict[str, Any]) -> Dict[str, Any]:
        ha = config.get("home_assistant") or {}
        base = str(ha.get("base_url") or "").rstrip("/")
        token = str(ha.get("token") or "").strip()
        if not base or not token:
            return {"ok": False, "provider": self.name, "error": "Home Assistant URL and token are required.", "devices": []}

        room_needle = str(config.get("room_name") or "Kitchen").lower()
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.get(f"{base}/api/states", headers=self._headers(ha))
            if not resp.is_success:
                return {"ok": False, "provider": self.name, "error": f"HTTP {resp.status_code}", "devices": []}
            devices = []
            for st in resp.json():
                eid = str(st.get("entity_id") or "")
                if not eid.startswith("light."):
                    continue
                attrs = st.get("attributes") or {}
                fname = str(attrs.get("friendly_name") or eid)
                devices.append(
                    {
                        "id": eid,
                        "name": fname,
                        "state": st.get("state"),
                        "matches_room": room_needle in fname.lower() or room_needle in eid.lower(),
                    }
                )
            matched = [d["id"] for d in devices if d["matches_room"]]
            return {
                "ok": True,
                "provider": self.name,
                "devices": devices,
                "matched_device_ids": matched,
                "summary": f"Found {len(devices)} Home Assistant light(s) ({len(matched)} matching '{config.get('room_name', 'Kitchen')}').",
            }
        except Exception as exc:
            return {"ok": False, "provider": self.name, "error": str(exc), "devices": []}

    async def capture_state(self, config: Dict[str, Any]) -> Optional[BulbState]:
        ha = config.get("home_assistant") or {}
        base = str(ha.get("base_url") or "").rstrip("/")
        token = str(ha.get("token") or "").strip()
        entities = [e for e in (ha.get("entity_ids") or []) if e]
        if not base or not token or not entities:
            return None

        raw_map: Dict[str, Any] = {}
        first_state: Optional[BulbState] = None
        try:
            async with httpx.AsyncClient(timeout=6.0) as client:
                for eid in entities:
                    resp = await client.get(f"{base}/api/states/{eid}", headers=self._headers(ha))
                    if not resp.is_success:
                        continue
                    data = resp.json()
                    attrs = data.get("attributes") or {}
                    raw_map[eid] = {"state": data.get("state"), "attributes": attrs}
                    if first_state is None:
                        is_on = data.get("state") == "on"
                        bri_255 = attrs.get("brightness")
                        bri_pct = clamp_int(round((float(bri_255) / 255.0) * 100.0), 0, 100, 80) if bri_255 is not None else (80 if is_on else 0)
                        rgb_attr = attrs.get("rgb_color")
                        ct_k = attrs.get("color_temp_kelvin")
                        if ct_k:
                            hx = kelvin_to_hex(int(ct_k))
                            first_state = BulbState(
                                on=is_on,
                                brightness_pct=bri_pct,
                                hex=hx,
                                rgb=list(hex_to_rgb(hx)),
                                color_temp_k=int(ct_k),
                                color_mode="color_temp",
                                raw_provider_states=raw_map,
                            )
                        elif isinstance(rgb_attr, list) and len(rgb_attr) == 3:
                            rgb_t = (int(rgb_attr[0]), int(rgb_attr[1]), int(rgb_attr[2]))
                            first_state = BulbState(
                                on=is_on,
                                brightness_pct=bri_pct,
                                hex=rgb_to_hex(rgb_t),
                                rgb=list(rgb_t),
                                color_temp_k=None,
                                color_mode="rgb",
                                raw_provider_states=raw_map,
                            )
                        else:
                            first_state = BulbState(
                                on=is_on,
                                brightness_pct=bri_pct,
                                hex="#FFE0B2",
                                rgb=[255, 224, 178],
                                color_temp_k=3000,
                                color_mode="color_temp",
                                raw_provider_states=raw_map,
                            )
            if first_state:
                first_state.raw_provider_states = raw_map
            return first_state
        except Exception as exc:
            logger.warning("Home Assistant capture_state error: %s", exc)
            return None

    async def apply_scene(self, config: Dict[str, Any], scene: LightScene, phase: str) -> Dict[str, Any]:
        ha = config.get("home_assistant") or {}
        base = str(ha.get("base_url") or "").rstrip("/")
        token = str(ha.get("token") or "").strip()
        entities = [e for e in (ha.get("entity_ids") or []) if e]
        if not base or not token or not entities:
            return {"ok": False, "provider": self.name, "error": "Home Assistant URL, token, and entity_ids are required."}

        payload = {
            "entity_id": entities,
            "rgb_color": list(hex_to_rgb(scene.hex)),
            "brightness_pct": clamp_int(scene.brightness_pct, 1, 100, 25),
            "transition": float(config.get("transition_seconds", 0.6)),
        }
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.post(
                    f"{base}/api/services/light/turn_on",
                    headers=self._headers(ha),
                    json=payload,
                )
            ok = resp.is_success
            return {
                "ok": ok,
                "provider": self.name,
                "phase": phase,
                "error": None if ok else f"HTTP {resp.status_code}: {resp.text[:200]}",
                "summary": (
                    f"[Home Assistant] Set {', '.join(entities)} -> {scene.hex} @ {scene.brightness_pct}%."
                    if ok
                    else f"[Home Assistant] HTTP {resp.status_code}"
                ),
            }
        except Exception as exc:
            return {"ok": False, "provider": self.name, "error": str(exc)}

    async def restore_state(self, config: Dict[str, Any], original: BulbState) -> Dict[str, Any]:
        ha = config.get("home_assistant") or {}
        base = str(ha.get("base_url") or "").rstrip("/")
        token = str(ha.get("token") or "").strip()
        entities = [e for e in (ha.get("entity_ids") or []) if e]
        if not base or not token or not entities:
            return {"ok": False, "provider": self.name, "error": "Home Assistant is not configured."}

        transition = float(config.get("transition_seconds", 0.6))
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                if original.raw_provider_states:
                    for eid, snapshot in original.raw_provider_states.items():
                        st = snapshot.get("state")
                        attrs = snapshot.get("attributes") or {}
                        if st != "on":
                            await client.post(
                                f"{base}/api/services/light/turn_off",
                                headers=self._headers(ha),
                                json={"entity_id": eid, "transition": transition},
                            )
                        else:
                            body: Dict[str, Any] = {"entity_id": eid, "transition": transition}
                            if attrs.get("brightness") is not None:
                                body["brightness"] = int(attrs["brightness"])
                            if attrs.get("color_temp_kelvin"):
                                body["color_temp_kelvin"] = int(attrs["color_temp_kelvin"])
                            elif attrs.get("rgb_color"):
                                body["rgb_color"] = attrs["rgb_color"]
                            elif attrs.get("hs_color"):
                                body["hs_color"] = attrs["hs_color"]
                            await client.post(
                                f"{base}/api/services/light/turn_on",
                                headers=self._headers(ha),
                                json=body,
                            )
                else:
                    if not original.on:
                        await client.post(
                            f"{base}/api/services/light/turn_off",
                            headers=self._headers(ha),
                            json={"entity_id": entities, "transition": transition},
                        )
                    else:
                        body = {
                            "entity_id": entities,
                            "brightness_pct": max(1, original.brightness_pct),
                            "transition": transition,
                        }
                        if original.color_temp_k and original.color_mode == "color_temp":
                            body["color_temp_kelvin"] = original.color_temp_k
                        else:
                            body["rgb_color"] = original.rgb
                        await client.post(
                            f"{base}/api/services/light/turn_on",
                            headers=self._headers(ha),
                            json=body,
                        )
            return {
                "ok": True,
                "provider": self.name,
                "summary": f"[Home Assistant] Restored {', '.join(entities)} to original settings.",
            }
        except Exception as exc:
            return {"ok": False, "provider": self.name, "error": str(exc)}


class PhilipsHueAdapter(LightProviderAdapter):
    """Philips Hue Bridge local REST API adapter."""

    name = "philips_hue"

    async def discover(self, config: Dict[str, Any]) -> Dict[str, Any]:
        hue = config.get("philips_hue") or {}
        ip = str(hue.get("bridge_ip") or "").strip()
        key = str(hue.get("app_key") or "").strip()
        if not ip or not key:
            return {"ok": False, "provider": self.name, "error": "Hue Bridge IP and App Key are required.", "devices": []}

        room_needle = str(config.get("room_name") or "Kitchen").lower()
        try:
            async with httpx.AsyncClient(timeout=6.0) as client:
                groups = (await client.get(f"http://{ip}/api/{key}/groups")).json()
            devices = []
            if isinstance(groups, dict):
                for gid, gdata in groups.items():
                    if not isinstance(gdata, dict):
                        continue
                    gname = str(gdata.get("name") or f"Group {gid}")
                    devices.append(
                        {
                            "id": str(gid),
                            "name": gname,
                            "type": gdata.get("type", "Room"),
                            "matches_room": room_needle in gname.lower(),
                        }
                    )
            return {
                "ok": True,
                "provider": self.name,
                "devices": devices,
                "matched_device_ids": [d["id"] for d in devices if d["matches_room"]],
                "summary": f"Found {len(devices)} Hue room/group(s).",
            }
        except Exception as exc:
            return {"ok": False, "provider": self.name, "error": str(exc), "devices": []}

    async def capture_state(self, config: Dict[str, Any]) -> Optional[BulbState]:
        hue = config.get("philips_hue") or {}
        ip = str(hue.get("bridge_ip") or "").strip()
        key = str(hue.get("app_key") or "").strip()
        t_type = str(hue.get("target_type") or "group")
        ids = [str(t) for t in (hue.get("target_ids") or []) if str(t).strip()]
        if not ip or not key or not ids:
            return None
        raw_map: Dict[str, Any] = {}
        try:
            async with httpx.AsyncClient(timeout=6.0) as client:
                for tid in ids:
                    path = f"groups/{tid}" if t_type == "group" else f"lights/{tid}"
                    resp = await client.get(f"http://{ip}/api/{key}/{path}")
                    if resp.is_success:
                        data = resp.json()
                        st = data.get("action") if t_type == "group" else data.get("state")
                        if isinstance(st, dict):
                            raw_map[tid] = st
            if not raw_map:
                return None
            first = next(iter(raw_map.values()))
            is_on = bool(first.get("on", True))
            bri = clamp_int(round((float(first.get("bri", 200)) / 254.0) * 100.0), 0, 100, 80)
            ct = first.get("ct")
            kelvin = clamp_int(1_000_000.0 / max(153.0, float(ct)), 2000, 6500, 3000) if ct else 3000
            hx = kelvin_to_hex(kelvin)
            return BulbState(
                on=is_on,
                brightness_pct=bri,
                hex=hx,
                rgb=list(hex_to_rgb(hx)),
                color_temp_k=kelvin if first.get("colormode") == "ct" else None,
                color_mode="color_temp" if first.get("colormode") == "ct" else "xy",
                raw_provider_states=raw_map,
            )
        except Exception as exc:
            logger.warning("Philips Hue capture_state error: %s", exc)
            return None

    async def apply_scene(self, config: Dict[str, Any], scene: LightScene, phase: str) -> Dict[str, Any]:
        hue = config.get("philips_hue") or {}
        ip = str(hue.get("bridge_ip") or "").strip()
        key = str(hue.get("app_key") or "").strip()
        t_type = str(hue.get("target_type") or "group")
        ids = [str(t) for t in (hue.get("target_ids") or []) if str(t).strip()]
        if not ip or not key or not ids:
            return {"ok": False, "provider": self.name, "error": "Hue Bridge IP, App Key, and target IDs are required."}

        xy = list(rgb_to_hue_xy(hex_to_rgb(scene.hex)))
        body = {
            "on": True,
            "bri": clamp_int(round((scene.brightness_pct / 100.0) * 254.0), 1, 254, 64),
            "xy": xy,
            "transitiontime": clamp_int(float(config.get("transition_seconds", 0.6)) * 10, 0, 50, 6),
        }
        try:
            async with httpx.AsyncClient(timeout=6.0) as client:
                for tid in ids:
                    endpoint = f"http://{ip}/api/{key}/groups/{tid}/action" if t_type == "group" else f"http://{ip}/api/{key}/lights/{tid}/state"
                    await client.put(endpoint, json=body)
            return {
                "ok": True,
                "provider": self.name,
                "phase": phase,
                "summary": f"[Philips Hue] Set target(s) {', '.join(ids)} -> {scene.hex} @ {scene.brightness_pct}%.",
            }
        except Exception as exc:
            return {"ok": False, "provider": self.name, "error": str(exc)}

    async def restore_state(self, config: Dict[str, Any], original: BulbState) -> Dict[str, Any]:
        hue = config.get("philips_hue") or {}
        ip = str(hue.get("bridge_ip") or "").strip()
        key = str(hue.get("app_key") or "").strip()
        t_type = str(hue.get("target_type") or "group")
        ids = [str(t) for t in (hue.get("target_ids") or []) if str(t).strip()]
        if not ip or not key or not ids:
            return {"ok": False, "provider": self.name, "error": "Philips Hue is not configured."}
        tt = clamp_int(float(config.get("transition_seconds", 0.6)) * 10, 0, 50, 6)
        try:
            async with httpx.AsyncClient(timeout=6.0) as client:
                for tid in ids:
                    raw = (original.raw_provider_states or {}).get(tid) or {}
                    if raw:
                        body: Dict[str, Any] = {"on": bool(raw.get("on", original.on)), "transitiontime": tt}
                        if body["on"]:
                            if "bri" in raw:
                                body["bri"] = int(raw["bri"])
                            if raw.get("colormode") == "ct" and "ct" in raw:
                                body["ct"] = int(raw["ct"])
                            elif "xy" in raw:
                                body["xy"] = raw["xy"]
                    else:
                        body = {"on": original.on, "transitiontime": tt}
                        if original.on:
                            body["bri"] = clamp_int(round((original.brightness_pct / 100.0) * 254.0), 1, 254, 200)
                            if original.color_temp_k:
                                body["ct"] = clamp_int(1_000_000.0 / original.color_temp_k, 153, 500, 333)
                    endpoint = f"http://{ip}/api/{key}/groups/{tid}/action" if t_type == "group" else f"http://{ip}/api/{key}/lights/{tid}/state"
                    await client.put(endpoint, json=body)
            return {"ok": True, "provider": self.name, "summary": "[Philips Hue] Restored original light settings."}
        except Exception as exc:
            return {"ok": False, "provider": self.name, "error": str(exc)}


class GoveeAdapter(LightProviderAdapter):
    """Govee Open API v1 adapter."""

    name = "govee"
    BASE = "https://openapi.api.govee.com/router/api/v1"

    async def discover(self, config: Dict[str, Any]) -> Dict[str, Any]:
        gv = config.get("govee") or {}
        api_key = str(gv.get("api_key") or "").strip()
        if not api_key:
            return {"ok": False, "provider": self.name, "error": "Govee API key is required.", "devices": []}
        room_needle = str(config.get("room_name") or "Kitchen").lower()
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.get(f"{self.BASE}/user/devices", headers={"Govee-API-Key": api_key})
            if not resp.is_success:
                return {"ok": False, "provider": self.name, "error": f"HTTP {resp.status_code}", "devices": []}
            devices = []
            for d in (resp.json().get("data") or []):
                name = str(d.get("deviceName") or d.get("device") or "")
                devices.append(
                    {
                        "id": str(d.get("device") or ""),
                        "sku": str(d.get("sku") or ""),
                        "name": name,
                        "matches_room": room_needle in name.lower(),
                    }
                )
            return {
                "ok": True,
                "provider": self.name,
                "devices": devices,
                "summary": f"Found {len(devices)} Govee device(s).",
            }
        except Exception as exc:
            return {"ok": False, "provider": self.name, "error": str(exc), "devices": []}

    async def capture_state(self, config: Dict[str, Any]) -> Optional[BulbState]:
        gv = config.get("govee") or {}
        api_key = str(gv.get("api_key") or "").strip()
        devs = gv.get("devices") or []
        if not api_key or not devs:
            return None
        raw_map: Dict[str, Any] = {}
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                for dev in devs:
                    resp = await client.post(
                        f"{self.BASE}/device/state",
                        headers={"Govee-API-Key": api_key, "Content-Type": "application/json"},
                        json={
                            "requestId": f"zeph-state-{int(time.time() * 1000)}",
                            "payload": {"sku": dev["sku"], "device": dev["device"]},
                        },
                    )
                    if resp.is_success:
                        raw_map[dev["device"]] = (resp.json().get("payload") or {}).get("capabilities") or []
            if not raw_map:
                return None
            caps = next(iter(raw_map.values()))
            is_on = True
            bri = 80
            kelvin: Optional[int] = 3000
            rgb = [255, 224, 178]
            mode = "color_temp"
            for cap in caps:
                inst = cap.get("instance")
                val = (cap.get("state") or {}).get("value")
                if inst == "powerSwitch" and val is not None:
                    is_on = bool(val)
                elif inst == "brightness" and val is not None:
                    bri = clamp_int(val, 0, 100, 80)
                elif inst == "colorTemperatureK" and val:
                    kelvin = int(val)
                    mode = "color_temp"
                elif inst == "colorRgb" and isinstance(val, int) and val > 0:
                    rgb = [(val >> 16) & 255, (val >> 8) & 255, val & 255]
                    kelvin = None
                    mode = "rgb"
            hx = kelvin_to_hex(kelvin) if mode == "color_temp" and kelvin else rgb_to_hex((rgb[0], rgb[1], rgb[2]))
            return BulbState(
                on=is_on,
                brightness_pct=bri,
                hex=hx,
                rgb=rgb,
                color_temp_k=kelvin,
                color_mode=mode,
                raw_provider_states=raw_map,
            )
        except Exception as exc:
            logger.warning("Govee capture_state error: %s", exc)
            return None

    async def _send_capability(
        self,
        client: httpx.AsyncClient,
        api_key: str,
        sku: str,
        device: str,
        cap_type: str,
        instance: str,
        value: Any,
    ) -> None:
        await client.post(
            f"{self.BASE}/device/control",
            headers={"Govee-API-Key": api_key, "Content-Type": "application/json"},
            json={
                "requestId": f"zeph-ctrl-{int(time.time() * 1000)}",
                "payload": {
                    "sku": sku,
                    "device": device,
                    "capability": {"type": cap_type, "instance": instance, "value": value},
                },
            },
        )

    async def apply_scene(self, config: Dict[str, Any], scene: LightScene, phase: str) -> Dict[str, Any]:
        gv = config.get("govee") or {}
        api_key = str(gv.get("api_key") or "").strip()
        devs = gv.get("devices") or []
        if not api_key or not devs:
            return {"ok": False, "provider": self.name, "error": "Govee API key and device list are required."}

        r, g, b = hex_to_rgb(scene.hex)
        rgb_int = (r << 16) + (g << 8) + b
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                for dev in devs:
                    await self._send_capability(client, api_key, dev["sku"], dev["device"], "devices.capabilities.on_off", "powerSwitch", 1)
                    await self._send_capability(client, api_key, dev["sku"], dev["device"], "devices.capabilities.range", "brightness", clamp_int(scene.brightness_pct, 1, 100, 25))
                    await self._send_capability(client, api_key, dev["sku"], dev["device"], "devices.capabilities.color_setting", "colorRgb", rgb_int)
            return {
                "ok": True,
                "provider": self.name,
                "phase": phase,
                "summary": f"[Govee] Set {len(devs)} bulb(s) -> {scene.hex} @ {scene.brightness_pct}%.",
            }
        except Exception as exc:
            return {"ok": False, "provider": self.name, "error": str(exc)}

    async def restore_state(self, config: Dict[str, Any], original: BulbState) -> Dict[str, Any]:
        gv = config.get("govee") or {}
        api_key = str(gv.get("api_key") or "").strip()
        devs = gv.get("devices") or []
        if not api_key or not devs:
            return {"ok": False, "provider": self.name, "error": "Govee is not configured."}
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                for dev in devs:
                    if not original.on:
                        await self._send_capability(client, api_key, dev["sku"], dev["device"], "devices.capabilities.on_off", "powerSwitch", 0)
                    else:
                        await self._send_capability(client, api_key, dev["sku"], dev["device"], "devices.capabilities.on_off", "powerSwitch", 1)
                        await self._send_capability(client, api_key, dev["sku"], dev["device"], "devices.capabilities.range", "brightness", max(1, original.brightness_pct))
                        if original.color_temp_k and original.color_mode == "color_temp":
                            await self._send_capability(client, api_key, dev["sku"], dev["device"], "devices.capabilities.color_setting", "colorTemperatureK", original.color_temp_k)
                        else:
                            rgb_int = (original.rgb[0] << 16) + (original.rgb[1] << 8) + original.rgb[2]
                            await self._send_capability(client, api_key, dev["sku"], dev["device"], "devices.capabilities.color_setting", "colorRgb", rgb_int)
            return {"ok": True, "provider": self.name, "summary": "[Govee] Restored original bulb settings."}
        except Exception as exc:
            return {"ok": False, "provider": self.name, "error": str(exc)}


class LifxAdapter(LightProviderAdapter):
    """LIFX HTTP Cloud API adapter."""

    name = "lifx"

    async def discover(self, config: Dict[str, Any]) -> Dict[str, Any]:
        lx = config.get("lifx") or {}
        token = str(lx.get("api_token") or "").strip()
        if not token:
            return {"ok": False, "provider": self.name, "error": "LIFX API token is required.", "devices": []}
        room_needle = str(config.get("room_name") or "Kitchen").lower()
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.get(
                    "https://api.lifx.com/v1/lights/all",
                    headers={"Authorization": f"Bearer {token}"},
                )
            if not resp.is_success:
                return {"ok": False, "provider": self.name, "error": f"HTTP {resp.status_code}", "devices": []}
            devices = []
            for item in resp.json():
                group = (item.get("group") or {}).get("name", "")
                label = str(item.get("label") or item.get("id"))
                devices.append(
                    {
                        "id": f"id:{item.get('id')}",
                        "name": label,
                        "room": group,
                        "matches_room": room_needle in group.lower() or room_needle in label.lower(),
                    }
                )
            return {"ok": True, "provider": self.name, "devices": devices, "summary": f"Found {len(devices)} LIFX bulb(s)."}
        except Exception as exc:
            return {"ok": False, "provider": self.name, "error": str(exc), "devices": []}

    async def capture_state(self, config: Dict[str, Any]) -> Optional[BulbState]:
        lx = config.get("lifx") or {}
        token = str(lx.get("api_token") or "").strip()
        selector = str(lx.get("selector") or "group:Kitchen").strip()
        if not token:
            return None
        try:
            async with httpx.AsyncClient(timeout=6.0) as client:
                resp = await client.get(
                    f"https://api.lifx.com/v1/lights/{selector}",
                    headers={"Authorization": f"Bearer {token}"},
                )
            if not resp.is_success:
                return None
            items = resp.json()
            if not isinstance(items, list) or not items:
                return None
            first = items[0]
            color = first.get("color") or {}
            sat = float(color.get("saturation", 0.0))
            hue_deg = float(color.get("hue", 0.0))
            kelvin = int(color.get("kelvin", 3000))
            bri = clamp_int(round(float(first.get("brightness", 0.8)) * 100.0), 0, 100, 80)
            if sat > 0.05:
                rgb = hsv_degrees_to_rgb(hue_deg, sat * 100.0, 100.0)
                return BulbState(
                    on=first.get("power") == "on",
                    brightness_pct=bri,
                    hex=rgb_to_hex(rgb),
                    rgb=list(rgb),
                    color_temp_k=None,
                    color_mode="hs",
                    raw_provider_states={"selector": selector, "first": first},
                )
            hx = kelvin_to_hex(kelvin)
            return BulbState(
                on=first.get("power") == "on",
                brightness_pct=bri,
                hex=hx,
                rgb=list(hex_to_rgb(hx)),
                color_temp_k=kelvin,
                color_mode="color_temp",
                raw_provider_states={"selector": selector, "first": first},
            )
        except Exception as exc:
            logger.warning("LIFX capture_state error: %s", exc)
            return None

    async def apply_scene(self, config: Dict[str, Any], scene: LightScene, phase: str) -> Dict[str, Any]:
        lx = config.get("lifx") or {}
        token = str(lx.get("api_token") or "").strip()
        selector = str(lx.get("selector") or "group:Kitchen").strip()
        if not token:
            return {"ok": False, "provider": self.name, "error": "LIFX API token is required."}
        r, g, b = hex_to_rgb(scene.hex)
        body = {
            "power": "on",
            "color": f"rgb:{r},{g},{b}",
            "brightness": round(clamp_int(scene.brightness_pct, 1, 100, 25) / 100.0, 2),
            "duration": float(config.get("transition_seconds", 0.6)),
        }
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.put(
                    f"https://api.lifx.com/v1/lights/{selector}/state",
                    headers={"Authorization": f"Bearer {token}"},
                    json=body,
                )
            ok = resp.is_success
            return {
                "ok": ok,
                "provider": self.name,
                "phase": phase,
                "error": None if ok else f"HTTP {resp.status_code}",
                "summary": f"[LIFX] Set {selector} -> {scene.hex} @ {scene.brightness_pct}%.",
            }
        except Exception as exc:
            return {"ok": False, "provider": self.name, "error": str(exc)}

    async def restore_state(self, config: Dict[str, Any], original: BulbState) -> Dict[str, Any]:
        lx = config.get("lifx") or {}
        token = str(lx.get("api_token") or "").strip()
        selector = str(lx.get("selector") or "group:Kitchen").strip()
        if not token:
            return {"ok": False, "provider": self.name, "error": "LIFX API token is required."}
        body: Dict[str, Any] = {
            "power": "on" if original.on else "off",
            "duration": float(config.get("transition_seconds", 0.6)),
        }
        if original.on:
            body["brightness"] = round(max(1, original.brightness_pct) / 100.0, 2)
            if original.color_temp_k and original.color_mode == "color_temp":
                body["color"] = f"kelvin:{original.color_temp_k}"
            else:
                body["color"] = f"rgb:{original.rgb[0]},{original.rgb[1]},{original.rgb[2]}"
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.put(
                    f"https://api.lifx.com/v1/lights/{selector}/state",
                    headers={"Authorization": f"Bearer {token}"},
                    json=body,
                )
            return {
                "ok": resp.is_success,
                "provider": self.name,
                "summary": f"[LIFX] Restored {selector} to original settings.",
            }
        except Exception as exc:
            return {"ok": False, "provider": self.name, "error": str(exc)}


class WizLocalAdapter(LightProviderAdapter):
    """WiZ Smart Bulb local LAN UDP adapter (port 38899, zero cloud keys needed)."""

    name = "wiz"
    PORT = 38899

    @staticmethod
    def _udp_exchange(ip: str, payload: Dict[str, Any], timeout: float = 1.5) -> Optional[Dict[str, Any]]:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(timeout)
        try:
            sock.sendto(json.dumps(payload).encode("utf-8"), (ip, WizLocalAdapter.PORT))
            data, _ = sock.recvfrom(4096)
            return json.loads(data.decode("utf-8"))
        except Exception:
            return None
        finally:
            sock.close()

    async def capture_state(self, config: Dict[str, Any]) -> Optional[BulbState]:
        ips = [ip for ip in ((config.get("wiz") or {}).get("bulb_ips") or []) if ip]
        if not ips:
            return None
        raw_map: Dict[str, Any] = {}
        for ip in ips:
            res = await asyncio.to_thread(self._udp_exchange, ip, {"method": "getPilot", "params": {}})
            if res and isinstance(res.get("result"), dict):
                raw_map[ip] = res["result"]
        if not raw_map:
            return None
        first = next(iter(raw_map.values()))
        is_on = bool(first.get("state", True))
        dim = clamp_int(first.get("dimming", 80), 0, 100, 80)
        temp = first.get("temp")
        if temp:
            hx = kelvin_to_hex(int(temp))
            return BulbState(
                on=is_on,
                brightness_pct=dim,
                hex=hx,
                rgb=list(hex_to_rgb(hx)),
                color_temp_k=int(temp),
                color_mode="color_temp",
                raw_provider_states=raw_map,
            )
        rgb = [int(first.get("r", 255)), int(first.get("g", 224)), int(first.get("b", 178))]
        return BulbState(
            on=is_on,
            brightness_pct=dim,
            hex=rgb_to_hex((rgb[0], rgb[1], rgb[2])),
            rgb=rgb,
            color_temp_k=None,
            color_mode="rgb",
            raw_provider_states=raw_map,
        )

    async def apply_scene(self, config: Dict[str, Any], scene: LightScene, phase: str) -> Dict[str, Any]:
        ips = [ip for ip in ((config.get("wiz") or {}).get("bulb_ips") or []) if ip]
        if not ips:
            return {"ok": False, "provider": self.name, "error": "Add one or more WiZ bulb IP addresses."}
        r, g, b = hex_to_rgb(scene.hex)
        # WiZ dimming supports 10..100
        dim = clamp_int(scene.brightness_pct, 10, 100, 25)
        payload = {"method": "setPilot", "params": {"state": True, "r": r, "g": g, "b": b, "dimming": dim}}
        successes = 0
        for ip in ips:
            res = await asyncio.to_thread(self._udp_exchange, ip, payload)
            if res:
                successes += 1
        return {
            "ok": successes > 0,
            "provider": self.name,
            "phase": phase,
            "summary": f"[WiZ LAN] Updated {successes}/{len(ips)} bulb(s) -> {scene.hex} @ {dim}%.",
            "error": None if successes > 0 else "No WiZ bulbs responded on UDP 38899.",
        }

    async def restore_state(self, config: Dict[str, Any], original: BulbState) -> Dict[str, Any]:
        ips = [ip for ip in ((config.get("wiz") or {}).get("bulb_ips") or []) if ip]
        if not ips:
            return {"ok": False, "provider": self.name, "error": "No WiZ bulb IPs configured."}
        for ip in ips:
            raw = (original.raw_provider_states or {}).get(ip) or {}
            if not raw.get("state", original.on):
                params: Dict[str, Any] = {"state": False}
            elif raw.get("temp"):
                params = {
                    "state": True,
                    "temp": int(raw["temp"]),
                    "dimming": clamp_int(raw.get("dimming", original.brightness_pct), 10, 100, 80),
                }
            else:
                params = {
                    "state": True,
                    "r": int(raw.get("r", original.rgb[0])),
                    "g": int(raw.get("g", original.rgb[1])),
                    "b": int(raw.get("b", original.rgb[2])),
                    "dimming": clamp_int(raw.get("dimming", original.brightness_pct), 10, 100, 80),
                }
            await asyncio.to_thread(self._udp_exchange, ip, {"method": "setPilot", "params": params})
        return {"ok": True, "provider": self.name, "summary": f"[WiZ LAN] Restored {len(ips)} bulb(s) to original settings."}


class WebhookAdapter(LightProviderAdapter):
    """Generic HTTP webhook bridge for IFTTT, Make, Node-RED, Homebridge, or custom relays."""

    name = "webhook"

    async def _post(self, config: Dict[str, Any], payload: Dict[str, Any]) -> Dict[str, Any]:
        wh = config.get("webhook") or {}
        url = str(wh.get("url") or "").strip()
        if not url:
            return {"ok": False, "provider": self.name, "error": "Webhook URL is required."}
        headers = {"Content-Type": "application/json"}
        auth = str(wh.get("auth_header") or "").strip()
        if auth:
            headers["Authorization"] = auth
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.post(url, headers=headers, json=payload)
            return {
                "ok": resp.is_success,
                "provider": self.name,
                "status_code": resp.status_code,
                "error": None if resp.is_success else f"HTTP {resp.status_code}",
            }
        except Exception as exc:
            return {"ok": False, "provider": self.name, "error": str(exc)}

    async def apply_scene(self, config: Dict[str, Any], scene: LightScene, phase: str) -> Dict[str, Any]:
        res = await self._post(
            config,
            {
                "event": "zephaniah_light_scene",
                "phase": phase,
                "room": config.get("room_name", "Kitchen"),
                "restore": False,
                "scene": scene.to_dict(),
            },
        )
        res["summary"] = (
            f"[Webhook] Sent {phase} ({scene.hex} @ {scene.brightness_pct}%)."
            if res.get("ok")
            else f"[Webhook] Failed: {res.get('error')}"
        )
        return res

    async def restore_state(self, config: Dict[str, Any], original: BulbState) -> Dict[str, Any]:
        res = await self._post(
            config,
            {
                "event": "zephaniah_light_restore",
                "phase": "idle",
                "room": config.get("room_name", "Kitchen"),
                "restore": True,
                "original_state": original.to_dict(),
            },
        )
        res["summary"] = (
            "[Webhook] Sent restore-original command."
            if res.get("ok")
            else f"[Webhook] Restore failed: {res.get('error')}"
        )
        return res


class AiDotAdapter(LightProviderAdapter):
    """Direct AiDot / Linkind / OREiN smart-bulb adapter (Cloud MQTT + Local LAN TCP:10000)."""

    name = "aidot"

    def __init__(
        self,
        on_session_updated: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> None:
        self.client = AiDotCloudClient(on_session_updated=on_session_updated)

    async def close(self) -> None:
        await self.client.close_mqtt()

    async def _resolve_targets(
        self, config: Dict[str, Any]
    ) -> Tuple[List[str], Dict[str, Dict[str, Any]], Optional[str]]:
        aidot_cfg = config.setdefault("aidot", {})
        meta_map: Dict[str, Dict[str, Any]] = dict(aidot_cfg.get("device_metadata") or {})
        raw_ids = aidot_cfg.get("device_ids") or []
        if isinstance(raw_ids, str):
            target_ids = [d.strip() for d in raw_ids.split(",") if d.strip()]
        else:
            target_ids = [str(d).strip() for d in raw_ids if str(d).strip()]

        # Auto-discover if no target IDs are configured or metadata is missing
        if not target_ids or any(did not in meta_map for did in target_ids):
            disc = await self.client.discover_lights(
                aidot_cfg, room_name=str(config.get("room_name") or "Kitchen")
            )
            discovered_meta = disc.get("device_metadata") or {}
            if isinstance(discovered_meta, dict) and discovered_meta:
                meta_map.update(discovered_meta)
                aidot_cfg["device_metadata"] = meta_map
                self.client._persist_session(aidot_cfg, {"device_metadata": meta_map})
            if not target_ids:
                matched = list(disc.get("matched_device_ids") or [])
                if matched:
                    target_ids = matched
                else:
                    target_ids = [
                        str(d["id"])
                        for d in (disc.get("devices") or [])
                        if isinstance(d, dict) and d.get("id")
                    ]
                if target_ids:
                    aidot_cfg["device_ids"] = target_ids
                    self.client._persist_session(aidot_cfg, {"device_ids": target_ids})

        if not target_ids:
            return [], meta_map, "No AiDot light bulbs found on this account."
        return target_ids, meta_map, None

    async def discover(self, config: Dict[str, Any]) -> Dict[str, Any]:
        aidot_cfg = config.setdefault("aidot", {})
        try:
            return await self.client.discover_lights(
                aidot_cfg, room_name=str(config.get("room_name") or "Kitchen")
            )
        except AiDotAuthError as exc:
            return {"ok": False, "provider": self.name, "error": str(exc)}
        except AiDotError as exc:
            return {"ok": False, "provider": self.name, "error": str(exc)}
        except Exception as exc:
            return {"ok": False, "provider": self.name, "error": f"AiDot discovery failed: {exc}"}

    async def capture_state(self, config: Dict[str, Any]) -> Optional[BulbState]:
        aidot_cfg = config.setdefault("aidot", {})
        try:
            target_ids, meta_map, err = await self._resolve_targets(config)
            if err or not target_ids:
                return None
            states_map = await self.client.fetch_fresh_device_states(aidot_cfg, target_ids, meta_map)
        except Exception as exc:
            logger.debug("AiDot capture_state fallback to baseline: %s", exc)
            return None

        if not states_map:
            return None

        raw_per_bulb: Dict[str, Any] = {}
        first_parsed: Optional[Dict[str, Any]] = None
        for did in target_ids:
            parsed = states_map.get(did)
            if not parsed:
                continue
            raw_per_bulb[did] = parsed
            if first_parsed is None:
                first_parsed = parsed

        if first_parsed is None:
            return None

        on_val = True if first_parsed.get("on") is None else bool(first_parsed["on"])
        bri = clamp_int(first_parsed.get("brightness_pct", 80), 0, 100, 80)
        cct = first_parsed.get("color_temp_k")
        rgb = first_parsed.get("rgb")
        mode = str(first_parsed.get("color_mode") or ("color_temp" if cct else "rgb"))

        if mode == "rgb" and isinstance(rgb, list) and len(rgb) == 3:
            rgb_list = [clamp_int(c, 0, 255, 255) for c in rgb]
            hex_val = rgb_to_hex((rgb_list[0], rgb_list[1], rgb_list[2]))
        else:
            mode = "color_temp"
            cct = clamp_int(cct or 3000, 1800, 6500, 3000)
            hex_val = kelvin_to_hex(cct)
            rgb_list = list(hex_to_rgb(hex_val))

        return BulbState(
            on=on_val,
            brightness_pct=bri,
            hex=hex_val,
            rgb=rgb_list,
            color_temp_k=cct,
            color_mode=mode,
            raw_provider_states={"aidot": raw_per_bulb},
        )

    async def apply_scene(self, config: Dict[str, Any], scene: LightScene, phase: str) -> Dict[str, Any]:
        aidot_cfg = config.setdefault("aidot", {})
        try:
            target_ids, meta_map, err = await self._resolve_targets(config)
        except (AiDotAuthError, AiDotError) as exc:
            return {"ok": False, "provider": self.name, "error": str(exc)}
        except Exception as exc:
            return {"ok": False, "provider": self.name, "error": f"AiDot error: {exc}"}

        if err:
            return {"ok": False, "provider": self.name, "error": err}

        r, g, b = hex_to_rgb(scene.hex)
        rgbw_val = encode_aidot_rgbw(r, g, b, 0)
        dim = clamp_int(scene.brightness_pct, 1, 100, 25)

        async def _send_one(did: str) -> Tuple[str, bool, str, Optional[str]]:
            meta = meta_map.get(did) or {}
            attr: Dict[str, Any] = {"OnOff": 1, "Dimming": dim}
            # Include RGBW unless product explicitly reports non-color bulb
            if meta.get("enable_rgbw", True):
                attr["RGBW"] = rgbw_val
            ok, via, send_err = await self.client.set_device_attributes(aidot_cfg, did, meta, attr)
            return did, ok, via, send_err

        results = await asyncio.gather(*(_send_one(did) for did in target_ids), return_exceptions=True)
        succeeded = 0
        used_transports: set[str] = set()
        errors: List[str] = []
        for item in results:
            if isinstance(item, Exception):
                errors.append(str(item))
                continue
            did, ok, via, send_err = item
            if ok:
                succeeded += 1
                used_transports.add(via)
            else:
                errors.append(f"{did}: {send_err or 'failed'}")

        via_label = "/".join(sorted(used_transports)) or str(aidot_cfg.get("transport") or "cloud")
        if succeeded == 0:
            return {
                "ok": False,
                "provider": self.name,
                "error": "; ".join(errors) or "Failed to reach AiDot bulbs.",
            }
        return {
            "ok": True,
            "provider": self.name,
            "transport": via_label,
            "updated_count": succeeded,
            "partial_errors": errors or None,
            "summary": (
                f"[AiDot {via_label.upper()}] {config.get('room_name', 'Kitchen')} ({succeeded} bulb(s)) "
                f"-> {scene.label} ({normalize_hex(scene.hex)} @ {dim}%)."
            ),
        }

    async def restore_state(self, config: Dict[str, Any], original: BulbState) -> Dict[str, Any]:
        aidot_cfg = config.setdefault("aidot", {})
        try:
            target_ids, meta_map, err = await self._resolve_targets(config)
        except (AiDotAuthError, AiDotError) as exc:
            return {"ok": False, "provider": self.name, "error": str(exc)}
        except Exception as exc:
            return {"ok": False, "provider": self.name, "error": f"AiDot restore error: {exc}"}

        if err:
            return {"ok": False, "provider": self.name, "error": err}

        per_bulb_saved = (original.raw_provider_states or {}).get("aidot") or {}

        async def _restore_one(did: str) -> Tuple[str, bool, str, Optional[str]]:
            meta = meta_map.get(did) or {}
            saved = per_bulb_saved.get(did) if isinstance(per_bulb_saved, dict) else None
            if isinstance(saved, dict):
                was_on = True if saved.get("on") is None else bool(saved["on"])
                dim = clamp_int(saved.get("brightness_pct", original.brightness_pct), 1, 100, 80)
                mode = str(saved.get("color_mode") or original.color_mode or "color_temp")
                cct = saved.get("color_temp_k") or original.color_temp_k
                rgbw_int = saved.get("rgbw_int32")
                rgb_saved = saved.get("rgb") or original.rgb
            else:
                was_on = bool(original.on)
                dim = clamp_int(original.brightness_pct, 1, 100, 80)
                mode = str(original.color_mode or "color_temp")
                cct = original.color_temp_k
                rgbw_int = None
                rgb_saved = original.rgb

            if not was_on:
                attr: Dict[str, Any] = {"OnOff": 0}
            elif mode == "rgb":
                if rgbw_int is not None and rgbw_int != 0:
                    packed = int(rgbw_int)
                elif isinstance(rgb_saved, (list, tuple)) and len(rgb_saved) == 3:
                    packed = encode_aidot_rgbw(int(rgb_saved[0]), int(rgb_saved[1]), int(rgb_saved[2]), 0)
                else:
                    r, g, b = hex_to_rgb(original.hex)
                    packed = encode_aidot_rgbw(r, g, b, 0)
                attr = {"OnOff": 1, "Dimming": dim, "RGBW": packed}
            else:
                cct_min = int(meta.get("cct_min") or 2200)
                cct_max = int(meta.get("cct_max") or 6500)
                target_cct = clamp_int(cct or 3000, cct_min, cct_max, 3000)
                attr = {"OnOff": 1, "Dimming": dim, "CCT": target_cct}

            ok, via, send_err = await self.client.set_device_attributes(aidot_cfg, did, meta, attr)
            return did, ok, via, send_err

        results = await asyncio.gather(*(_restore_one(did) for did in target_ids), return_exceptions=True)
        succeeded = 0
        used_transports: set[str] = set()
        errors: List[str] = []
        for item in results:
            if isinstance(item, Exception):
                errors.append(str(item))
                continue
            did, ok, via, send_err = item
            if ok:
                succeeded += 1
                used_transports.add(via)
            else:
                errors.append(f"{did}: {send_err or 'failed'}")

        via_label = "/".join(sorted(used_transports)) or str(aidot_cfg.get("transport") or "cloud")
        if succeeded == 0:
            return {
                "ok": False,
                "provider": self.name,
                "error": "; ".join(errors) or "Failed to restore AiDot bulbs.",
            }
        return {
            "ok": True,
            "provider": self.name,
            "transport": via_label,
            "restored_count": succeeded,
            "summary": (
                f"[AiDot {via_label.upper()}] Restored {succeeded} {config.get('room_name', 'Kitchen')} "
                f"bulb(s) to original settings."
            ),
        }


# ---------------------------------------------------------------------------
# Main SmartLightsController Orchestrator
# ---------------------------------------------------------------------------
class SmartLightsController:
    """Listens to Zephaniah assistant state events & synchronizes Kitchen Lights cleanly."""

    STATE_CONFIG_KEY = "smart_lights_config"
    STATE_SNAPSHOT_KEY = "smart_lights_original_snapshot"

    def __init__(
        self,
        settings: ZephaniahSettings,
        memory: MemoryManager,
        events: EventBus,
    ) -> None:
        self.settings = settings
        self.memory = memory
        self.events = events

        defaults = default_config_from_settings(settings)
        persisted = self.memory.get_state(self.STATE_CONFIG_KEY)
        self._config: Dict[str, Any] = (
            _merge_config(defaults, persisted) if isinstance(persisted, dict) else defaults
        )

        self._simulator = SimulatorAdapter()
        self._simulator.set_baseline(BulbState.from_dict(self._config.get("simulator_baseline") or {}), reset_current=True)
        self._aidot = AiDotAdapter(on_session_updated=self._persist_aidot_session)
        self._adapters: Dict[str, LightProviderAdapter] = {
            "simulator": self._simulator,
            "aidot": self._aidot,
            "google_home_mcp": GoogleHomeMCPAdapter(on_token_refreshed=self._persist_refreshed_google_token),
            "home_assistant": HomeAssistantAdapter(),
            "philips_hue": PhilipsHueAdapter(),
            "govee": GoveeAdapter(),
            "lifx": LifxAdapter(),
            "wiz": WizLocalAdapter(),
            "webhook": WebhookAdapter(),
        }

        saved_snap = self.memory.get_state(self.STATE_SNAPSHOT_KEY)
        self._original_snapshot: Optional[BulbState] = (
            BulbState.from_dict(saved_snap) if isinstance(saved_snap, dict) else None
        )
        self._override_active: bool = self._original_snapshot is not None
        self._active_phase: str = "idle"
        self._active_color_hex: str = (
            self._simulator.get_current(self._config).hex
            if self._config.get("provider") == "simulator"
            else "#FFE0B2"
        )
        self._active_brightness_pct: int = (
            self._simulator.get_current(self._config).brightness_pct
            if self._config.get("provider") == "simulator"
            else 80
        )
        self._active_on: bool = self._simulator.get_current(self._config).on
        self._last_error: Optional[str] = None
        self._last_updated_at: Optional[str] = None
        self._idle_deadline: Optional[float] = None
        self._idle_task: Optional[asyncio.Task[None]] = None
        self._pulse_task: Optional[asyncio.Task[None]] = None
        self._pulse_generation: int = 0
        self._lock = asyncio.Lock()
        self._subscribed = False

    def _persist_refreshed_google_token(self, access_token: str, expires_at: float) -> None:
        self._config.setdefault("google_home_mcp", {})["access_token"] = access_token
        self._config["google_home_mcp"]["token_expires_at"] = expires_at
        self.memory.set_state(self.STATE_CONFIG_KEY, self._config)

    def _persist_aidot_session(self, updates: Dict[str, Any]) -> None:
        aidot_sec = self._config.setdefault("aidot", {})
        for k, v in updates.items():
            if k == "device_metadata" and isinstance(v, dict) and isinstance(aidot_sec.get(k), dict):
                aidot_sec[k].update(v)
            else:
                aidot_sec[k] = v
        self.memory.set_state(self.STATE_CONFIG_KEY, self._config)

    def start(self) -> None:
        if not self._subscribed:
            self.events.subscribe(self._on_event)
            self._subscribed = True
            logger.info(
                "SmartLightsController online (provider=%s | room=%s | idle_timeout=%ss).",
                self._config.get("provider"),
                self._config.get("room_name"),
                self._config.get("idle_timeout_seconds"),
            )

    async def stop(self) -> None:
        self._cancel_idle_timer()
        self._cancel_pulse_timer()
        try:
            await self._aidot.close()
        except Exception:
            pass
        if self._subscribed:
            self.events.unsubscribe(self._on_event)
            self._subscribed = False

    def _cancel_idle_timer(self) -> None:
        self._idle_deadline = None
        if self._idle_task and not self._idle_task.done():
            self._idle_task.cancel()
        self._idle_task = None

    def _cancel_pulse_timer(self) -> None:
        self._pulse_generation += 1
        if self._pulse_task and not self._pulse_task.done():
            self._pulse_task.cancel()
        self._pulse_task = None

    def _start_scene_pulse(self, scene: LightScene, phase: str) -> None:
        self._cancel_pulse_timer()
        if not scene.pulse_hex:
            return
        start_hex = normalize_hex(scene.hex)
        end_hex = normalize_hex(scene.pulse_hex, start_hex)
        if start_hex == end_hex:
            return

        gen = self._pulse_generation
        period = max(1.2, min(12.0, float(scene.pulse_period_seconds or 3.6)))
        is_sim = str(self._config.get("provider") or "simulator") == "simulator"
        step_interval = 0.25 if is_sim else 0.75

        async def _pulse_loop() -> None:
            started_at = time.monotonic()
            try:
                while True:
                    await asyncio.sleep(step_interval)
                    if gen != self._pulse_generation:
                        return
                    elapsed = time.monotonic() - started_at
                    # Smooth cosine blend between start_hex (Blue) and end_hex (Purple)
                    mix = 0.5 - 0.5 * math.cos(2.0 * math.pi * elapsed / period)
                    blended_hex = interpolate_hex(start_hex, end_hex, mix)
                    async with self._lock:
                        if (
                            gen != self._pulse_generation
                            or self._active_phase != phase
                            or not self._override_active
                        ):
                            return
                        adapter = self._current_adapter()
                        step_scene = LightScene(
                            label=scene.label,
                            hex=blended_hex,
                            brightness_pct=scene.brightness_pct,
                            pulse_hex=end_hex,
                            pulse_period_seconds=period,
                        )
                        step_cfg = {**self._config, "transition_seconds": step_interval}
                        res = await adapter.apply_scene(step_cfg, step_scene, phase)
                        self._active_color_hex = blended_hex
                        self._active_brightness_pct = scene.brightness_pct
                        self._last_updated_at = datetime.now(timezone.utc).isoformat()
                        if not res.get("ok"):
                            self._last_error = str(res.get("error") or "Pulse update failed")
                            return
                    await self._emit_status(reason=f"pulse:{phase}")
            except asyncio.CancelledError:
                return
            except Exception as exc:
                logger.debug("SmartLights pulse loop stopped: %s", exc)

        try:
            self._pulse_task = asyncio.create_task(_pulse_loop())
        except RuntimeError:
            self._pulse_task = None

    def _schedule_idle_restore(self) -> None:
        self._cancel_idle_timer()
        timeout_s = clamp_int(self._config.get("idle_timeout_seconds", 30), 5, 600, 30)
        self._idle_deadline = time.time() + timeout_s

        async def _countdown() -> None:
            try:
                await asyncio.sleep(timeout_s)
                if self._active_phase == "standby":
                    self.memory.working.assistant_state = "idle"
                    await self.events.emit("state_change", {"state": "idle", "reason": "idle_timeout"})
            except asyncio.CancelledError:
                return

        try:
            self._idle_task = asyncio.create_task(_countdown())
        except RuntimeError:
            self._idle_deadline = None

    def get_config(self, *, redacted: bool = True) -> Dict[str, Any]:
        return redact_config_for_client(self._config) if redacted else json.loads(json.dumps(self._config))

    async def update_config(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        close_aidot = False
        async with self._lock:
            prev_aidot = dict(self._config.get("aidot") or {})
            self._config = _merge_config(self._config, patch)
            new_aidot = self._config.get("aidot") or {}
            if (
                prev_aidot.get("username") != new_aidot.get("username")
                or prev_aidot.get("password") != new_aidot.get("password")
                or prev_aidot.get("country_code") != new_aidot.get("country_code")
            ):
                close_aidot = True
            self.memory.set_state(self.STATE_CONFIG_KEY, self._config)
            baseline = BulbState.from_dict(self._config.get("simulator_baseline") or {})
            if not self._override_active:
                self._simulator.set_baseline(baseline, reset_current=True)
                if self._config.get("provider") == "simulator":
                    self._active_on = baseline.on
                    self._active_color_hex = baseline.hex
                    self._active_brightness_pct = baseline.brightness_pct
        if close_aidot:
            await self._aidot.close()
        await self._emit_status()
        return self.status()

    async def save_google_home_tokens(
        self,
        *,
        access_token: str,
        refresh_token: str = "",
        token_expires_at: float = 0,
    ) -> Dict[str, Any]:
        patch: Dict[str, Any] = {
            "google_home_mcp": {
                "access_token": access_token,
                "token_expires_at": token_expires_at,
            }
        }
        if refresh_token:
            patch["google_home_mcp"]["refresh_token"] = refresh_token
        return await self.update_config(patch)

    @staticmethod
    def map_assistant_state_to_phase(assistant_state: str) -> str:
        st = (assistant_state or "").strip().lower()
        if st in ("listening", "wake_word", "wake"):
            return "wake_word"
        if st in ("reasoning", "speaking", "responding"):
            return "responding"
        if st == "standby":
            return "standby"
        if st in ("idle", "waiting", "awaiting_approval", "muted"):
            return "idle"
        return "idle"

    async def _on_event(self, envelope: Dict[str, Any]) -> None:
        ev_type = envelope.get("type")
        payload = envelope.get("payload") or {}
        if ev_type in ("wake_word_detected", "barge_in"):
            await self.sync_for_phase("wake_word", reason=str(ev_type))
        elif ev_type == "state_change":
            st = str(payload.get("state") or "")
            phase = self.map_assistant_state_to_phase(st)
            await self.sync_for_phase(phase, reason=f"state:{st}")

    def _current_adapter(self) -> LightProviderAdapter:
        provider = str(self._config.get("provider") or "simulator")
        return self._adapters.get(provider, self._simulator)

    def _scene_for_phase(self, phase: str) -> LightScene:
        scenes = self._config.get("scenes") or default_scenes()
        raw = scenes.get(phase) or default_scenes().get(phase) or default_scenes()["standby"]
        pulse_raw = raw.get("pulse_hex")
        return LightScene(
            label=str(raw.get("label") or phase),
            hex=normalize_hex(str(raw.get("hex") or "#10B981")),
            brightness_pct=clamp_int(raw.get("brightness_pct", 25), 1, 100, 25),
            pulse_hex=normalize_hex(str(pulse_raw)) if pulse_raw else None,
            pulse_period_seconds=float(raw.get("pulse_period_seconds") or 3.6),
        )

    async def sync_for_phase(
        self,
        phase: str,
        *,
        reason: str = "manual",
        force: bool = False,
    ) -> Dict[str, Any]:
        """Apply the requested lighting phase or restore original lights on `idle`."""
        normalized_phase = self.map_assistant_state_to_phase(phase)
        if not self._config.get("enabled", True) and not force:
            return {"ok": True, "skipped": True, "reason": "smart_lights_disabled", "status": self.status()}

        async with self._lock:
            adapter = self._current_adapter()
            if normalized_phase == "idle":
                self._cancel_idle_timer()
                self._cancel_pulse_timer()
                if self._override_active and self._original_snapshot is not None:
                    res = await adapter.restore_state(self._config, self._original_snapshot)
                    restored = self._original_snapshot
                    self._override_active = False
                    self._original_snapshot = None
                    self.memory.set_state(self.STATE_SNAPSHOT_KEY, None)
                    self._active_phase = "idle"
                    self._active_on = restored.on
                    self._active_color_hex = restored.hex
                    self._active_brightness_pct = restored.brightness_pct
                    self._last_error = None if res.get("ok") else str(res.get("error") or "Restore failed")
                    self._last_updated_at = datetime.now(timezone.utc).isoformat()
                else:
                    self._active_phase = "idle"
                    if self._config.get("provider") == "simulator":
                        base = BulbState.from_dict(self._config.get("simulator_baseline") or {})
                        self._simulator.set_baseline(base, reset_current=True)
                        self._active_on = base.on
                        self._active_color_hex = base.hex
                        self._active_brightness_pct = base.brightness_pct
                    res = {
                        "ok": True,
                        "provider": adapter.name,
                        "summary": f"{self._config.get('room_name', 'Kitchen')} lights already at original settings.",
                    }
            else:
                # Skip duplicate calls for the exact same active phase unless forced
                if not force and self._override_active and self._active_phase == normalized_phase:
                    if normalized_phase == "standby":
                        self._schedule_idle_restore()
                    return {"ok": True, "deduplicated": True, "status": self.status()}

                self._cancel_pulse_timer()

                # Snapshot original bulb state ONCE before Zephaniah makes its first change
                if not self._override_active:
                    captured = await adapter.capture_state(self._config)
                    if captured is None:
                        captured = BulbState.from_dict(self._config.get("simulator_baseline") or {})
                    self._original_snapshot = captured
                    self._override_active = True
                    self.memory.set_state(self.STATE_SNAPSHOT_KEY, captured.to_dict())

                scene = self._scene_for_phase(normalized_phase)
                res = await adapter.apply_scene(self._config, scene, normalized_phase)
                self._active_phase = normalized_phase
                self._active_on = True
                self._active_color_hex = scene.hex
                self._active_brightness_pct = scene.brightness_pct
                self._last_error = None if res.get("ok") else str(res.get("error") or "Apply failed")
                self._last_updated_at = datetime.now(timezone.utc).isoformat()

                if normalized_phase == "standby":
                    self._schedule_idle_restore()
                else:
                    self._cancel_idle_timer()

                if res.get("ok") and scene.pulse_hex:
                    self._start_scene_pulse(scene, normalized_phase)

        await self._emit_status(reason=reason)
        return {**res, "status": self.status()}

    async def discover_devices(self) -> Dict[str, Any]:
        adapter = self._current_adapter()
        result = await adapter.discover(self._config)
        # If Google Home MCP found matching kitchen lights, cache metadata for action commands
        if result.get("ok") and adapter.name == "google_home_mcp":
            devices = result.get("devices") or []
            meta = {
                d["id"]: {
                    "type": d.get("type", "DEVICE"),
                    "name": d.get("name", d["id"]),
                    "room": d.get("room", ""),
                    "commands": d.get("commands") or [],
                }
                for d in devices
                if isinstance(d, dict) and d.get("id")
            }
            patch: Dict[str, Any] = {"google_home_mcp": {"device_metadata": meta}}
            if result.get("structure_id") and not (self._config.get("google_home_mcp") or {}).get("structure_id"):
                patch["google_home_mcp"]["structure_id"] = result["structure_id"]
            if result.get("matched_device_ids") and not (self._config.get("google_home_mcp") or {}).get("device_ids"):
                patch["google_home_mcp"]["device_ids"] = result["matched_device_ids"]
            await self.update_config(patch)
        elif result.get("ok") and adapter.name == "aidot":
            meta = result.pop("device_metadata", None)
            patch = {"aidot": {}}
            if isinstance(meta, dict) and meta:
                patch["aidot"]["device_metadata"] = meta
            if result.get("matched_device_ids") and not (self._config.get("aidot") or {}).get("device_ids"):
                patch["aidot"]["device_ids"] = result["matched_device_ids"]
            if patch["aidot"]:
                await self.update_config(patch)
        return result

    async def test_connection(self) -> Dict[str, Any]:
        return await self.discover_devices()

    async def restore_now(self, reason: str = "manual_restore") -> Dict[str, Any]:
        return await self.sync_for_phase("idle", reason=reason, force=True)

    def status(self) -> Dict[str, Any]:
        idle_remaining: Optional[int] = None
        if self._idle_deadline is not None:
            idle_remaining = max(0, int(round(self._idle_deadline - time.time())))
        return {
            "enabled": bool(self._config.get("enabled", True)),
            "provider": str(self._config.get("provider") or "simulator"),
            "room_name": str(self._config.get("room_name") or "Kitchen"),
            "active_phase": self._active_phase,
            "override_active": self._override_active,
            "current": {
                "on": self._active_on,
                "hex": self._active_color_hex,
                "rgb": list(hex_to_rgb(self._active_color_hex)),
                "brightness_pct": self._active_brightness_pct,
            },
            "original_snapshot": self._original_snapshot.to_dict() if self._original_snapshot else None,
            "idle_timeout_seconds": clamp_int(self._config.get("idle_timeout_seconds", 30), 5, 600, 30),
            "idle_restore_in_seconds": idle_remaining,
            "scenes": self._config.get("scenes") or default_scenes(),
            "last_error": self._last_error,
            "last_updated_at": self._last_updated_at,
            "config": redact_config_for_client(self._config),
        }

    async def _emit_status(self, reason: str = "update") -> None:
        await self.events.emit(
            "smart_lights_updated",
            {
                "reason": reason,
                **self.status(),
            },
        )
