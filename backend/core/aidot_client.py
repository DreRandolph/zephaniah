"""AiDot Cloud REST + Persistent Cloud MQTT-over-WSS + Local LAN TCP:10000 Client.

Supports direct, subscription-free control of AiDot / Linkind / OREiN smart bulbs
from both cloud deployments (Render, Railway, Fly, Docker) via AiDot's Arnoo Cloud
MQTT WebSocket broker (`wss://{region}-mqtt.arnoo.com:8443/mqtt`) AND local home
networks via AiDot's encrypted LAN TCP:10000 protocol.
"""

from __future__ import annotations

import asyncio
import base64
import ctypes
import hashlib
import ipaddress
import json
import logging
import queue
import secrets
import ssl
import string
import struct
import threading
import time
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import httpx

logger = logging.getLogger("zephaniah.aidot")

AIDOT_APP_ID = "1383974540041977857"
AIDOT_LEEDARSON_APP_ID = "1392315867093508098"
AIDOT_API_ROOT_TEMPLATE = "https://prod-{region}-api.arnoo.com"
AIDOT_API_V35_TEMPLATE = "https://prod-{region}-api.arnoo.com/v35"
AIDOT_SMARTHOME_TEMPLATE = "https://{region}-smarthome.arnoo.com:443"
AIDOT_MQTT_FALLBACK_TEMPLATE = "wss://{region}-mqtt.arnoo.com:8443/mqtt"

AIDOT_PUBLIC_KEY_PEM = b"""
-----BEGIN PUBLIC KEY-----
MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQCtQAnPCi8ksPnS1Du6z96PsKfN
p2Gp/f/bHwlrAdplbX3p7/TnGpnbJGkLq8uRxf6cw+vOthTsZjkPCF7CatRvRnTj
c9fcy7yE0oXa5TloYyXD6GkxgftBbN/movkJJGQCc7gFavuYoAdTRBOyQoXBtm0m
kXMSjXOldI/290b9BQIDAQAB
-----END PUBLIC KEY-----
"""

# Country ISO code -> (AiDot countryKey display name, Arnoo cloud region)
AIDOT_COUNTRIES: Dict[str, Tuple[str, str]] = {
    "US": ("United States", "us"),
    "CA": ("Canada", "us"),
    "MX": ("Mexico", "us"),
    "BR": ("Brazil", "us"),
    "AR": ("Argentina", "us"),
    "CL": ("Chile", "us"),
    "CO": ("Colombia", "us"),
    "PE": ("Peru", "us"),
    "GB": ("United Kingdom", "eu"),
    "UK": ("United Kingdom", "eu"),
    "IE": ("Ireland", "eu"),
    "DE": ("Germany", "eu"),
    "FR": ("France", "eu"),
    "ES": ("Spain", "eu"),
    "IT": ("Italy", "eu"),
    "NL": ("Netherlands", "eu"),
    "BE": ("Belgium", "eu"),
    "SE": ("Sweden", "eu"),
    "NO": ("Norway", "eu"),
    "DK": ("Denmark", "eu"),
    "FI": ("Finland", "eu"),
    "PL": ("Poland", "eu"),
    "CH": ("Switzerland", "eu"),
    "AT": ("Austria", "eu"),
    "PT": ("Portugal", "eu"),
    "CZ": ("Czech Republic", "eu"),
    "JP": ("Japan", "jp"),
    "AU": ("Australia", "jp"),
    "NZ": ("New Zealand", "jp"),
    "SG": ("Singapore", "jp"),
    "IN": ("India", "jp"),
    "KR": ("South Korea", "jp"),
    "TW": ("Taiwan", "jp"),
    "HK": ("Hong Kong", "jp"),
    "MY": ("Malaysia", "jp"),
    "TH": ("Thailand", "jp"),
    "PH": ("Philippines", "jp"),
    "ID": ("Indonesia", "jp"),
    "VN": ("Vietnam", "jp"),
    "AE": ("United Arab Emirates", "jp"),
    "SA": ("Saudi Arabia", "jp"),
    "ZA": ("South Africa", "eu"),
}

_KNOWN_REGIONS = frozenset({"us", "eu", "jp"})
_SESSION_ID_ALPHABET = string.ascii_lowercase + string.ascii_uppercase + string.digits

# Server error codes from AiDot / Arnoo REST API
_ERR_TOKEN_EXPIRED = 21026
_ERR_LOGIN_INVALID_CODES = frozenset({21025, 21027, 21041})
_ERR_BAD_CREDENTIALS = 560080


class AiDotError(RuntimeError):
    """Base error for AiDot Cloud/LAN operations."""


class AiDotAuthError(AiDotError):
    """Authentication or session failure against AiDot Cloud."""


def resolve_aidot_country(country_code: str) -> Tuple[str, str, str]:
    """Resolve country code -> (normalized_code, country_name, region)."""
    clean = (country_code or "US").strip().upper()
    if clean in AIDOT_COUNTRIES:
        name, region = AIDOT_COUNTRIES[clean]
        return ("GB" if clean == "UK" else clean), name, region
    if clean.lower() in _KNOWN_REGIONS:
        region = clean.lower()
        default_for_region = {"us": ("US", "United States"), "eu": ("GB", "United Kingdom"), "jp": ("JP", "Japan")}
        c_code, c_name = default_for_region[region]
        return c_code, c_name, region
    return "US", "United States", "us"


def generate_terminal_id() -> str:
    """Stable 32-char MD5 hex terminal identifier for AiDot login."""
    return hashlib.md5(secrets.token_bytes(16)).hexdigest()


def generate_mqtt_session_id() -> str:
    """21-char alphanumeric session ID for AiDot mqttConfig2."""
    return "".join(secrets.choice(_SESSION_ID_ALPHABET) for _ in range(21))


def rsa_encrypt_aidot_password(password: str) -> str:
    """Encrypt an AiDot account password with AiDot's RSA-PKCS1v15 public key."""
    try:
        from cryptography.hazmat.backends import default_backend
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import padding
    except ImportError as exc:  # pragma: no cover - installed via requirements.txt
        raise AiDotError(
            "The 'cryptography' package is required for AiDot login. Install it via requirements.txt."
        ) from exc

    public_key = serialization.load_pem_public_key(
        AIDOT_PUBLIC_KEY_PEM, backend=default_backend()
    )
    encrypted = public_key.encrypt(
        password.encode("utf-8"),
        padding.PKCS1v15(),
    )
    return base64.b64encode(encrypted).decode("utf-8")


def _aes_ecb_encrypt(plaintext: bytes, key: bytes) -> bytes:
    from cryptography.hazmat.backends import default_backend
    from cryptography.hazmat.primitives import padding as sym_padding
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    padder = sym_padding.PKCS7(algorithms.AES.block_size).padder()
    padded = padder.update(plaintext) + padder.finalize()
    cipher = Cipher(algorithms.AES(key), modes.ECB(), backend=default_backend())
    enc = cipher.encryptor()
    return enc.update(padded) + enc.finalize()


def _aes_ecb_decrypt(ciphertext: bytes, key: bytes) -> bytes:
    from cryptography.hazmat.backends import default_backend
    from cryptography.hazmat.primitives import padding as sym_padding
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    cipher = Cipher(algorithms.AES(key), modes.ECB(), backend=default_backend())
    dec = cipher.decryptor()
    padded = dec.update(ciphertext) + dec.finalize()
    unpadder = sym_padding.PKCS7(algorithms.AES.block_size).unpadder()
    return unpadder.update(padded) + unpadder.finalize()


def encode_aidot_rgbw(r: int, g: int, b: int, w: int = 0) -> int:
    """Pack (r, g, b, w) 0..255 into AiDot's signed 32-bit RGBW integer."""
    r_c = max(0, min(255, int(r)))
    g_c = max(0, min(255, int(g)))
    b_c = max(0, min(255, int(b)))
    w_c = max(0, min(255, int(w)))
    u32 = (r_c << 24) | (g_c << 16) | (b_c << 8) | w_c
    return ctypes.c_int32(u32).value


def decode_aidot_rgbw(value: Any) -> Tuple[int, int, int, int]:
    """Unpack AiDot's signed 32-bit RGBW integer into (r, g, b, w)."""
    u32 = int(value) & 0xFFFFFFFF
    return (
        (u32 >> 24) & 0xFF,
        (u32 >> 16) & 0xFF,
        (u32 >> 8) & 0xFF,
        u32 & 0xFF,
    )


def _to_optional_int(val: Any) -> Optional[int]:
    if val is None or val == "":
        return None
    if isinstance(val, bool):
        return 1 if val else 0
    try:
        return int(round(float(val)))
    except (TypeError, ValueError):
        return None


def parse_aidot_properties(props: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Parse AiDot device `properties` or MQTT `attr` into normalized bulb attributes."""
    src = props if isinstance(props, dict) else {}
    on_raw = src.get("OnOff")
    if on_raw is None:
        on_raw = src.get("onOff")
    on_int = _to_optional_int(on_raw)
    on_val: Optional[bool] = None if on_int is None else (on_int != 0)

    dim_raw = src.get("Dimming")
    if dim_raw is None:
        dim_raw = src.get("dimming")
    dim_int = _to_optional_int(dim_raw)
    if dim_int is not None:
        dim_int = max(0, min(100, dim_int))

    cct_raw = src.get("CCT")
    if cct_raw is None:
        cct_raw = src.get("cct")
    cct_int = _to_optional_int(cct_raw)
    if cct_int is not None and cct_int <= 0:
        cct_int = None

    rgbw_raw = src.get("RGBW")
    if rgbw_raw is None:
        rgbw_raw = src.get("rgbw")
    rgbw_int = _to_optional_int(rgbw_raw)

    last_mode_raw = str(src.get("lastNotifyCctRgbw") or "").strip().lower()
    color_mode: Optional[str] = None
    if "rgb" in last_mode_raw:
        color_mode = "rgb"
    elif "cct" in last_mode_raw:
        color_mode = "color_temp"
    elif rgbw_int is not None and rgbw_int != 0 and cct_int is None:
        color_mode = "rgb"
    elif cct_int is not None:
        color_mode = "color_temp"
    elif rgbw_int is not None and rgbw_int != 0:
        color_mode = "rgb"

    rgb: Optional[List[int]] = None
    if rgbw_int is not None and rgbw_int != 0:
        r, g, b, _w = decode_aidot_rgbw(rgbw_int)
        rgb = [r, g, b]

    return {
        "on": on_val,
        "brightness_pct": dim_int,
        "color_temp_k": cct_int,
        "rgbw_int32": rgbw_int,
        "rgb": rgb,
        "color_mode": color_mode,
    }


def _is_valid_ipv4(ip_str: str) -> bool:
    if not ip_str:
        return False
    try:
        ipaddress.IPv4Address(ip_str.strip())
        return True
    except ValueError:
        return False


def _is_camera_device(device: Dict[str, Any]) -> bool:
    model_id = str(device.get("modelId") or "").upper()
    dev_type = str(device.get("type") or "").strip().lower()
    return "IPC" in model_id or dev_type in ("camera", "ipc", "doorbell")


def _is_light_device(device: Dict[str, Any]) -> bool:
    if _is_camera_device(device):
        return False
    dev_type = str(device.get("type") or "").strip().lower()
    if any(tok in dev_type for tok in ("light", "bulb", "lamp", "strip", "led")):
        return True
    product = device.get("product") if isinstance(device.get("product"), dict) else {}
    for svc in product.get("serviceModules") or []:
        if isinstance(svc, dict):
            ident = str(svc.get("identity") or "").lower()
            if "light" in ident or "rgbw" in ident or "cct" in ident or "dimm" in ident:
                return True
    props = device.get("properties") if isinstance(device.get("properties"), dict) else {}
    if any(k in props for k in ("RGBW", "CCT", "Dimming")):
        return True
    return False


def _extract_product_capabilities(product: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    enable_rgbw = False
    enable_cct = False
    cct_min = 2700
    cct_max = 6500
    if isinstance(product, dict):
        for svc in product.get("serviceModules") or []:
            if not isinstance(svc, dict):
                continue
            ident = str(svc.get("identity") or "").strip().lower()
            if ident == "control.light.rgbw":
                enable_rgbw = True
                enable_cct = True
            elif ident == "control.light.cct":
                enable_cct = True
                props = svc.get("properties") or []
                if isinstance(props, list) and props and isinstance(props[0], dict):
                    try:
                        cct_min = int(props[0].get("minValue", cct_min))
                        cct_max = int(props[0].get("maxValue", cct_max))
                    except (TypeError, ValueError):
                        pass
    return {
        "enable_rgbw": enable_rgbw,
        "enable_cct": enable_cct,
        "cct_min": cct_min,
        "cct_max": cct_max,
    }


def _build_wss_broker_url(host_or_url: str, fallback_region: str) -> str:
    raw = (host_or_url or "").strip()
    if not raw:
        return AIDOT_MQTT_FALLBACK_TEMPLATE.format(region=fallback_region)
    if "://" in raw:
        parsed = urlparse(raw)
        if parsed.scheme.lower() in ("ws", "http", "tcp", "mqtt"):
            # Refuse plaintext MQTT downgrade; upgrade to wss
            host = parsed.netloc or parsed.path
            path = parsed.path if parsed.netloc else "/mqtt"
            return f"wss://{host}{path or '/mqtt'}"
        return raw
    clean = raw.rstrip("/")
    return f"wss://{clean}" if "/" in clean else f"wss://{clean}/mqtt"


class _AiDotPersistentMqtt:
    """Thread-safe persistent MQTT-over-WSS client for an AiDot account."""

    _AUTH_REFUSAL_RCS = frozenset({4, 5, 134, 135})

    def __init__(
        self,
        broker_url: str,
        username: str,
        password: str,
        client_id: str,
        *,
        on_shadow_update: Optional[Callable[[str, Dict[str, Any]], None]] = None,
        on_auth_refused: Optional[Callable[[int], None]] = None,
    ) -> None:
        self.broker_url = broker_url
        self.username = username
        self.password = password
        self.client_id = client_id
        self._on_shadow_update = on_shadow_update
        self._on_auth_refused = on_auth_refused

        self._client: Any = None
        self._lock = threading.Lock()
        self._connected = threading.Event()
        self._auth_refused = threading.Event()
        self._retired = False
        self._started = False
        self._subs: set[str] = set()
        self._collectors: List[queue.Queue[Tuple[str, str]]] = []
        self._last_rc: Optional[int] = None

    @property
    def is_auth_refused(self) -> bool:
        return self._auth_refused.is_set()

    @property
    def is_connected(self) -> bool:
        return self._connected.is_set() and not self._retired

    def _build_client(self) -> Tuple[Any, str, int]:
        try:
            import paho.mqtt.client as paho
        except ImportError as exc:  # pragma: no cover - installed via requirements.txt
            raise AiDotError(
                "The 'paho-mqtt' package is required for AiDot Cloud control. Install it via requirements.txt."
            ) from exc

        parsed = urlparse(self.broker_url)
        host = parsed.hostname or self.broker_url
        port = parsed.port or (8443 if parsed.scheme in ("wss", "https") else 1883)
        use_tls = parsed.scheme in ("wss", "https", "mqtts")
        ws_path = parsed.path or "/mqtt"

        try:
            client = paho.Client(
                callback_api_version=paho.CallbackAPIVersion.VERSION2,
                client_id=self.client_id,
                transport="websockets",
            )
        except AttributeError:  # pragma: no cover - paho v1 compat
            client = paho.Client(client_id=self.client_id, transport="websockets")

        client.ws_set_options(path=ws_path)
        if self.username:
            client.username_pw_set(self.username, self.password or "")
        if use_tls:
            client.tls_set_context(ssl.create_default_context())
        try:
            client.reconnect_delay_set(min_delay=1, max_delay=20)
        except Exception:
            pass
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message
        return client, host, port

    def _on_connect(self, client: Any, _ud: Any, _flags: Any, reason_code: Any, _props: Any = None) -> None:
        try:
            rc = int(reason_code)
        except (TypeError, ValueError):
            rc = getattr(reason_code, "value", -1)
        self._last_rc = rc
        if rc == 0:
            with self._lock:
                subs = list(self._subs)
            for topic in subs:
                try:
                    client.subscribe(topic, qos=0)
                except Exception:
                    logger.debug("AiDot MQTT resubscribe failed for %s", topic)
            self._connected.set()
            logger.debug("AiDot MQTT connected (%s as %s)", self.broker_url, self.client_id)
        elif rc in self._AUTH_REFUSAL_RCS:
            self._auth_refused.set()
            self._connected.clear()
            logger.warning("AiDot MQTT broker rejected credentials (rc=%s).", rc)
            if self._on_auth_refused:
                try:
                    self._on_auth_refused(rc)
                except Exception:
                    pass
        else:
            logger.warning("AiDot MQTT connect failed (rc=%s).", rc)

    def _on_disconnect(self, _client: Any, _ud: Any, *args: Any, **kwargs: Any) -> None:
        self._connected.clear()

    def _on_message(self, _client: Any, _ud: Any, msg: Any) -> None:
        payload = (
            msg.payload.decode("utf-8", errors="replace")
            if isinstance(msg.payload, (bytes, bytearray))
            else str(msg.payload)
        )
        topic = str(msg.topic or "")
        if self._on_shadow_update:
            try:
                parsed = json.loads(payload)
                if isinstance(parsed, dict):
                    inner = parsed.get("payload")
                    if isinstance(inner, dict) and isinstance(inner.get("attr"), dict):
                        dev_id = str(inner.get("devId") or parsed.get("id") or parsed.get("deviceId") or "")
                        if dev_id:
                            self._on_shadow_update(dev_id, inner["attr"])
            except Exception:
                pass
        with self._lock:
            collectors = list(self._collectors)
        for q in collectors:
            try:
                q.put_nowait((topic, payload))
            except queue.Full:
                pass

    def ensure_connected_sync(self, timeout: float = 8.0) -> bool:
        if self._retired or self._auth_refused.is_set():
            return False
        if self._connected.is_set():
            return True
        with self._lock:
            if self._retired:
                return False
            if self._client is None:
                client, host, port = self._build_client()
                self._client = client
                self._started = True
                client.connect_async(host, port, keepalive=60)
                client.loop_start()

        deadline = time.monotonic() + max(0.5, timeout)
        while time.monotonic() < deadline:
            if self._connected.is_set():
                return True
            if self._auth_refused.is_set() or self._retired:
                return False
            time.sleep(0.05)
        return self._connected.is_set()

    def subscribe_sync(self, topics: List[str]) -> None:
        new_topics: List[str] = []
        with self._lock:
            for t in topics:
                if t and t not in self._subs:
                    self._subs.add(t)
                    new_topics.append(t)
            client = self._client
        if client is not None and self._connected.is_set():
            for t in new_topics:
                try:
                    client.subscribe(t, qos=0)
                except Exception:
                    pass

    def publish_and_collect_sync(
        self,
        pub_topic: str,
        payload_str: str,
        sub_topics: List[str],
        *,
        match_seq: Optional[str] = None,
        match_method: Optional[str] = None,
        connect_timeout: float = 8.0,
        ack_timeout: float = 1.5,
    ) -> Tuple[bool, List[Dict[str, Any]], Optional[str]]:
        """Publish an MQTT command and optionally wait briefly for matching reply."""
        if not self.ensure_connected_sync(timeout=connect_timeout):
            if self._auth_refused.is_set():
                return False, [], "mqtt_auth_refused"
            return False, [], "mqtt_connect_timeout"

        self.subscribe_sync(sub_topics)
        collector: queue.Queue[Tuple[str, str]] = queue.Queue(maxsize=128)
        with self._lock:
            self._collectors.append(collector)
            client = self._client

        messages: List[Dict[str, Any]] = []
        try:
            if client is None:
                return False, [], "mqtt_client_closed"
            info = client.publish(pub_topic, payload_str, qos=1)
            try:
                info.wait_for_publish(timeout=min(3.0, max(1.0, ack_timeout + 1.0)))
            except Exception:
                pass
            if getattr(info, "rc", 0) != 0:
                return False, [], f"mqtt_publish_rc_{getattr(info, 'rc', -1)}"

            if ack_timeout <= 0:
                return True, [], None

            deadline = time.monotonic() + ack_timeout
            while time.monotonic() < deadline:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                try:
                    topic, raw = collector.get(timeout=min(0.1, remaining))
                except queue.Empty:
                    if self._auth_refused.is_set():
                        return False, messages, "mqtt_auth_refused"
                    continue
                try:
                    parsed = json.loads(raw)
                except Exception:
                    continue
                if not isinstance(parsed, dict):
                    continue
                messages.append({"topic": topic, "data": parsed})
                if match_seq and str(parsed.get("seq") or "") == match_seq:
                    return True, messages, None
                if match_method and str(parsed.get("method") or "") == match_method:
                    return True, messages, None
            return True, messages, None
        finally:
            with self._lock:
                if collector in self._collectors:
                    self._collectors.remove(collector)

    def close(self) -> None:
        with self._lock:
            self._retired = True
            client = self._client
            self._client = None
            self._started = False
        self._connected.clear()
        if client is not None:
            try:
                client.disconnect()
            except Exception:
                pass
            try:
                client.loop_stop()
            except Exception:
                pass


class AiDotCloudClient:
    """Async client for AiDot Cloud REST + Cloud MQTT + optional Local LAN TCP:10000."""

    def __init__(
        self,
        *,
        on_session_updated: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> None:
        self._on_session_updated = on_session_updated
        self._mqtt: Optional[_AiDotPersistentMqtt] = None
        self._mqtt_cred_key: Optional[Tuple[str, str]] = None
        self._mqtt_lock = asyncio.Lock()
        self._auth_lock = asyncio.Lock()
        self._seq_counter = 0
        self._shadow_attrs: Dict[str, Dict[str, Any]] = {}
        self._announced_connect = False

    def _next_seq(self) -> str:
        self._seq_counter = (self._seq_counter + 1) % 999999
        return f"zph{int(time.time() * 1000) % 1000000:06d}{self._seq_counter:03d}"

    def _on_shadow_update(self, dev_id: str, attr: Dict[str, Any]) -> None:
        if not dev_id or not isinstance(attr, dict):
            return
        cur = self._shadow_attrs.setdefault(dev_id, {})
        cur.update(attr)

    def _persist_session(self, aidot_cfg: Dict[str, Any], updates: Dict[str, Any]) -> None:
        for k, v in updates.items():
            aidot_cfg[k] = v
        if self._on_session_updated:
            try:
                self._on_session_updated(dict(updates))
            except Exception as exc:
                logger.debug("AiDot session persist callback failed: %s", exc)

    def _ensure_install_ids(self, aidot_cfg: Dict[str, Any]) -> Tuple[str, str]:
        updates: Dict[str, Any] = {}
        terminal_id = str(aidot_cfg.get("terminal_id") or "").strip()
        if not terminal_id:
            terminal_id = generate_terminal_id()
            updates["terminal_id"] = terminal_id
        mqtt_session_id = str(aidot_cfg.get("mqtt_session_id") or "").strip()
        if len(mqtt_session_id) != 21:
            mqtt_session_id = generate_mqtt_session_id()
            updates["mqtt_session_id"] = mqtt_session_id
        if updates:
            self._persist_session(aidot_cfg, updates)
        return terminal_id, mqtt_session_id

    @staticmethod
    def _v35_headers(access_token: str = "") -> Dict[str, str]:
        headers = {
            "Appid": AIDOT_APP_ID,
            "Terminal": "app",
            "Content-Type": "application/json",
            "Accept": "application/json, text/plain, */*",
        }
        if access_token:
            headers["Token"] = access_token
        return headers

    async def login(self, aidot_cfg: Dict[str, Any], *, force: bool = False) -> Dict[str, Any]:
        """Ensure we have a valid AiDot Cloud access_token + user_id, logging in if needed."""
        async with self._auth_lock:
            existing_token = str(aidot_cfg.get("access_token") or "").strip()
            existing_uid = str(aidot_cfg.get("user_id") or "").strip()
            _c_code, country_name, region = resolve_aidot_country(str(aidot_cfg.get("country_code") or "US"))
            stored_region = str(aidot_cfg.get("region") or "").strip().lower()

            if not force and existing_token and existing_uid and (not stored_region or stored_region == region):
                return {
                    "access_token": existing_token,
                    "refresh_token": str(aidot_cfg.get("refresh_token") or "").strip(),
                    "user_id": existing_uid,
                    "region": stored_region or region,
                }

            username = str(aidot_cfg.get("username") or "").strip()
            password = str(aidot_cfg.get("password") or "")
            if not username or not password:
                raise AiDotAuthError(
                    "AiDot email and password are required. Enter your AiDot account credentials in Settings -> Kitchen Lights."
                )

            terminal_id, _ = self._ensure_install_ids(aidot_cfg)
            url = f"{AIDOT_API_V35_TEMPLATE.format(region=region)}/users/loginWithFreeVerification"
            payload = {
                "countryKey": f"region:{country_name}",
                "username": username,
                "password": rsa_encrypt_aidot_password(password),
                "terminalId": terminal_id,
                "webVersion": "0.5.0",
                "area": "America/New_York",
                "UTC": "UTC-5",
            }
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(url, headers=self._v35_headers(), json=payload)
            try:
                body = resp.json()
            except Exception:
                body = {}

            code = body.get("code") if isinstance(body, dict) else None
            if code == _ERR_BAD_CREDENTIALS:
                raise AiDotAuthError("AiDot email or password is incorrect.")
            if resp.status_code >= 400:
                msg = (
                    body.get("message") or body.get("msg") or resp.text[:200]
                    if isinstance(body, dict)
                    else resp.text[:200]
                )
                raise AiDotAuthError(f"AiDot login failed (HTTP {resp.status_code}): {msg}")

            data = body.get("data") if isinstance(body, dict) and isinstance(body.get("data"), dict) else body
            if not isinstance(data, dict):
                raise AiDotAuthError("Unexpected AiDot login response format.")

            access_token = str(data.get("accessToken") or "").strip()
            refresh_token = str(data.get("refreshToken") or "").strip()
            user_id = str(data.get("id") or data.get("userId") or "").strip()
            if not access_token or not user_id:
                err_msg = data.get("message") or data.get("msg") or f"code={code}"
                raise AiDotAuthError(f"AiDot login did not return a session token ({err_msg}).")

            session_updates = {
                "access_token": access_token,
                "refresh_token": refresh_token,
                "user_id": user_id,
                "region": region,
            }
            self._persist_session(aidot_cfg, session_updates)
            # Clear stale MQTT connection so it reconnects with fresh user credentials
            await self.close_mqtt()
            return session_updates

    async def refresh_token(self, aidot_cfg: Dict[str, Any]) -> Dict[str, Any]:
        """Refresh the AiDot Cloud access token using the stored refresh token."""
        refresh_tok = str(aidot_cfg.get("refresh_token") or "").strip()
        if not refresh_tok:
            return await self.login(aidot_cfg, force=True)

        _c_code, _c_name, default_region = resolve_aidot_country(str(aidot_cfg.get("country_code") or "US"))
        region = str(aidot_cfg.get("region") or default_region).strip().lower() or default_region
        url = f"{AIDOT_API_V35_TEMPLATE.format(region=region)}/users/refreshToken"
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                url,
                headers=self._v35_headers(),
                json={"refreshToken": refresh_tok},
            )
        try:
            body = resp.json()
        except Exception:
            body = {}

        code = body.get("code") if isinstance(body, dict) else None
        if resp.status_code >= 400 or code in _ERR_LOGIN_INVALID_CODES:
            return await self.login(aidot_cfg, force=True)

        data = body.get("data") if isinstance(body, dict) and isinstance(body.get("data"), dict) else body
        access_token = str((data or {}).get("accessToken") or "").strip()
        new_refresh = str((data or {}).get("refreshToken") or "").strip()
        if not access_token:
            return await self.login(aidot_cfg, force=True)

        updates: Dict[str, Any] = {"access_token": access_token}
        if new_refresh:
            updates["refresh_token"] = new_refresh
        self._persist_session(aidot_cfg, updates)
        return {
            "access_token": access_token,
            "refresh_token": new_refresh or refresh_tok,
            "user_id": str(aidot_cfg.get("user_id") or ""),
            "region": region,
        }

    async def api_get(self, aidot_cfg: Dict[str, Any], path: str, *, _retried: bool = False) -> Any:
        """Authenticated GET against AiDot Cloud v35 REST API with auto token refresh."""
        session = await self.login(aidot_cfg)
        region = session["region"]
        url = f"{AIDOT_API_V35_TEMPLATE.format(region=region)}{path}"
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(url, headers=self._v35_headers(session["access_token"]))
        try:
            body = resp.json()
        except Exception:
            body = {}

        code = body.get("code") if isinstance(body, dict) else None
        if not _retried and (
            resp.status_code == 401
            or code == _ERR_TOKEN_EXPIRED
            or code in _ERR_LOGIN_INVALID_CODES
        ):
            if code == _ERR_TOKEN_EXPIRED:
                await self.refresh_token(aidot_cfg)
            else:
                await self.login(aidot_cfg, force=True)
            return await self.api_get(aidot_cfg, path, _retried=True)

        if resp.status_code >= 400:
            msg = (
                body.get("message") or body.get("msg") or resp.text[:200]
                if isinstance(body, dict)
                else resp.text[:200]
            )
            raise AiDotError(f"AiDot API GET {path} failed (HTTP {resp.status_code}): {msg}")
        return body

    async def discover_lights(self, aidot_cfg: Dict[str, Any], room_name: str = "Kitchen") -> Dict[str, Any]:
        """List all AiDot light devices across owned AND shared houses."""
        houses_raw = await self.api_get(aidot_cfg, "/houses")
        houses = houses_raw if isinstance(houses_raw, list) else (houses_raw.get("data") if isinstance(houses_raw, dict) else [])
        if not isinstance(houses, list):
            houses = []

        all_devices: List[Dict[str, Any]] = []
        room_map: Dict[str, str] = {}
        house_names: Dict[str, str] = {}
        house_owners: Dict[str, bool] = {}

        for house in houses:
            if not isinstance(house, dict) or not house.get("id"):
                continue
            hid = str(house["id"])
            hname = str(house.get("name") or "")
            house_names[hid] = hname
            house_owners[hid] = bool(house.get("isOwner", True))

            for rlist_key in ("rooms", "roomList"):
                for rm in house.get(rlist_key) or []:
                    if isinstance(rm, dict) and rm.get("id"):
                        room_map[str(rm["id"])] = str(rm.get("name") or "")

            # Best-effort room lookup (some AiDot API versions expose /rooms?houseId=...)
            if not any(house.get(k) for k in ("rooms", "roomList")):
                try:
                    rooms_raw = await self.api_get(aidot_cfg, f"/rooms?houseId={hid}")
                    rooms_list = (
                        rooms_raw
                        if isinstance(rooms_raw, list)
                        else (rooms_raw.get("data") if isinstance(rooms_raw, dict) else [])
                    )
                    if isinstance(rooms_list, list):
                        for rm in rooms_list:
                            if isinstance(rm, dict) and rm.get("id"):
                                room_map[str(rm["id"])] = str(rm.get("name") or "")
                except Exception:
                    pass

            devs_raw = await self.api_get(aidot_cfg, f"/devices?houseId={hid}")
            devs_list = (
                devs_raw
                if isinstance(devs_raw, list)
                else (devs_raw.get("data") if isinstance(devs_raw, dict) else [])
            )
            if isinstance(devs_list, list):
                for dev in devs_list:
                    if isinstance(dev, dict) and dev.get("id"):
                        dev_copy = dict(dev)
                        dev_copy.setdefault("houseId", hid)
                        all_devices.append(dev_copy)

        # Enrich with product capabilities (RGBW vs CCT) in one batch call
        product_ids = sorted({str(d.get("productId")) for d in all_devices if d.get("productId")})
        product_map: Dict[str, Dict[str, Any]] = {}
        if product_ids:
            try:
                prods_raw = await self.api_get(aidot_cfg, f"/products/{','.join(product_ids)}")
                prods_list = (
                    prods_raw
                    if isinstance(prods_raw, list)
                    else (prods_raw.get("data") if isinstance(prods_raw, dict) else [])
                )
                if isinstance(prods_list, list):
                    for prod in prods_list:
                        if isinstance(prod, dict) and prod.get("id"):
                            product_map[str(prod["id"])] = prod
            except Exception as exc:
                logger.debug("AiDot /products lookup skipped: %s", exc)

        room_query = (room_name or "").strip().lower()
        lights: List[Dict[str, Any]] = []
        matched_ids: List[str] = []
        metadata_map: Dict[str, Dict[str, Any]] = {}

        for dev in all_devices:
            pid = str(dev.get("productId") or "")
            if pid and pid in product_map:
                dev["product"] = product_map[pid]
            if not _is_light_device(dev):
                continue

            dev_id = str(dev["id"])
            dev_name = str(dev.get("name") or dev_id)
            hid = str(dev.get("houseId") or "")
            rid = str(dev.get("roomId") or "")
            rname = room_map.get(rid) or ""
            hname = house_names.get(hid) or ""
            caps = _extract_product_capabilities(dev.get("product"))
            props = dev.get("properties") if isinstance(dev.get("properties"), dict) else {}
            parsed_props = parse_aidot_properties(props)

            # Seed live shadow cache from REST properties
            if props:
                self._on_shadow_update(dev_id, props)

            aes_list = dev.get("aesKey")
            aes_key = ""
            if isinstance(aes_list, list) and aes_list and aes_list[0]:
                aes_key = str(aes_list[0])
            elif isinstance(aes_list, str):
                aes_key = aes_list

            haystack = f"{rname} {dev_name} {hname}".lower()
            matches = bool(room_query and room_query in haystack)
            if matches:
                matched_ids.append(dev_id)

            meta = {
                "id": dev_id,
                "name": dev_name,
                "model_id": str(dev.get("modelId") or ""),
                "type": str(dev.get("type") or "light"),
                "house_id": hid,
                "house_name": hname,
                "is_owner": house_owners.get(hid, True),
                "room_id": rid,
                "room": rname or hname,
                "online": bool(dev.get("online", True)),
                "direct_id": str(dev.get("directId") or ""),
                "parent_id": str(dev.get("parentId") or ""),
                "password": str(dev.get("password") or ""),
                "aes_key": aes_key,
                "simple_version": dev.get("simpleVersion"),
                "ip_address": str(props.get("ipAddress") or ""),
                "enable_rgbw": caps["enable_rgbw"] or ("RGBW" in props),
                "enable_cct": caps["enable_cct"] or ("CCT" in props),
                "cct_min": caps["cct_min"],
                "cct_max": caps["cct_max"],
            }
            metadata_map[dev_id] = meta

            lights.append(
                {
                    "id": dev_id,
                    "name": dev_name,
                    "model": meta["model_id"],
                    "room": meta["room"],
                    "house": hname,
                    "shared_home": not meta["is_owner"],
                    "online": meta["online"],
                    "ip_address": meta["ip_address"],
                    "supports_color": meta["enable_rgbw"],
                    "supports_cct": meta["enable_cct"],
                    "state": parsed_props,
                    "matches_room": matches,
                }
            )

        return {
            "ok": True,
            "provider": "aidot",
            "devices": lights,
            "matched_device_ids": matched_ids,
            "device_metadata": metadata_map,
            "houses_count": len(houses),
            "summary": (
                f"Found {len(lights)} AiDot light(s) across {len(houses)} home(s) "
                f"({len(matched_ids)} matching '{room_name}')."
            ),
        }

    async def _fetch_mqtt_credentials(self, aidot_cfg: Dict[str, Any]) -> Tuple[str, str, str, str]:
        """Resolve (broker_url, mqtt_user, mqtt_password, client_id) via AiDot Cloud."""
        session = await self.login(aidot_cfg)
        region = session["region"]
        user_id = session["user_id"]
        access_token = session["access_token"]
        _, mqtt_session_id = self._ensure_install_ids(aidot_cfg)

        api_root = AIDOT_API_ROOT_TEMPLATE.format(region=region)
        fallback_broker = AIDOT_MQTT_FALLBACK_TEMPLATE.format(region=region)
        common_headers = {
            "appid": AIDOT_APP_ID,
            "owner": user_id,
            "token": access_token,
            "terminal": "app",
            "locale": "en-US",
            "accept": "application/json, text/plain, */*",
        }

        async with httpx.AsyncClient(timeout=10.0) as client:
            # Strategy 1 (Proven Primary): GET /commons/userConfig
            try:
                resp = await client.get(f"{api_root}/commons/userConfig", headers=common_headers)
                if resp.status_code < 400:
                    body = resp.json()
                    data = body.get("data") if isinstance(body, dict) and isinstance(body.get("data"), dict) else body
                    if isinstance(data, dict):
                        mqtt_block = data.get("mqtt") or {}
                        if isinstance(mqtt_block, str):
                            try:
                                mqtt_block = json.loads(mqtt_block)
                            except Exception:
                                mqtt_block = {}
                        pwd = str(
                            data.get("mqttPassword")
                            or data.get("mqqtPwd")
                            or data.get("mqttPwd")
                            or (mqtt_block.get("password") if isinstance(mqtt_block, dict) else "")
                            or ""
                        ).strip()
                        cid = str(
                            data.get("mqttClientId")
                            or (mqtt_block.get("clientId") if isinstance(mqtt_block, dict) else "")
                            or f"app-{user_id}"
                        ).strip()
                        host = str(
                            data.get("mqttServerUrl")
                            or (mqtt_block.get("host") if isinstance(mqtt_block, dict) else "")
                            or ""
                        ).strip()
                        if pwd:
                            return _build_wss_broker_url(host, region), user_id, pwd, cid
            except Exception as exc:
                logger.debug("AiDot /commons/userConfig failed: %s", exc)

            # Strategy 2 (App Per-Install Session): GET /v25/commons/mqttConfig2
            try:
                resp = await client.get(
                    f"{api_root}/v25/commons/mqttConfig2",
                    headers=common_headers,
                    params={"sessionType": "App", "sessionId": mqtt_session_id},
                )
                if resp.status_code < 400:
                    body = resp.json()
                    data = body.get("data") if isinstance(body, dict) and isinstance(body.get("data"), dict) else body
                    if isinstance(data, dict):
                        host = str(data.get("host") or "").strip()
                        cid = str(data.get("clientId") or "").strip()
                        pwd = str(data.get("password") or "").strip()
                        if host and cid and pwd:
                            return _build_wss_broker_url(host, region), user_id, pwd, cid
            except Exception as exc:
                logger.debug("AiDot /v25/commons/mqttConfig2 failed: %s", exc)

            # Strategy 3: Smarthome getServerUrlConfig
            try:
                smarthome_url = f"{AIDOT_SMARTHOME_TEMPLATE.format(region=region)}/commonController/getServerUrlConfig"
                smarthome_headers = {
                    "appid": AIDOT_LEEDARSON_APP_ID,
                    "token": access_token,
                    "owner": user_id,
                    "terminal": "app",
                    "Accept": "application/json",
                }
                resp = await client.get(
                    smarthome_url,
                    headers=smarthome_headers,
                    params={"version": "1.0.1", "clientId": f"app-{user_id}"},
                )
                if resp.status_code < 400:
                    body = resp.json()
                    data = body.get("data") if isinstance(body, dict) and isinstance(body.get("data"), dict) else body
                    if isinstance(data, dict):
                        host = str(data.get("mqttServerUrl") or data.get("mqttHost") or "").strip()
                        pwd = str(data.get("mqttPassword") or data.get("password") or "").strip()
                        cid = str(data.get("mqttClientId") or f"app-{user_id}").strip()
                        if pwd:
                            return _build_wss_broker_url(host, region), user_id, pwd, cid
            except Exception as exc:
                logger.debug("AiDot getServerUrlConfig failed: %s", exc)

        # Strategy 4: Fallback to regional broker with (user_id, access_token)
        return fallback_broker, user_id, access_token, f"app-{user_id}"

    async def _get_mqtt(self, aidot_cfg: Dict[str, Any], *, force_rebuild: bool = False) -> _AiDotPersistentMqtt:
        async with self._mqtt_lock:
            cred_key = (
                str(aidot_cfg.get("user_id") or ""),
                str(aidot_cfg.get("region") or ""),
            )
            if (
                not force_rebuild
                and self._mqtt is not None
                and not self._mqtt.is_auth_refused
                and self._mqtt_cred_key == cred_key
            ):
                return self._mqtt

            if self._mqtt is not None:
                old = self._mqtt
                self._mqtt = None
                self._announced_connect = False
                await asyncio.to_thread(old.close)

            broker_url, mqtt_user, mqtt_pwd, client_id = await self._fetch_mqtt_credentials(aidot_cfg)
            conn = _AiDotPersistentMqtt(
                broker_url=broker_url,
                username=mqtt_user,
                password=mqtt_pwd,
                client_id=client_id,
                on_shadow_update=self._on_shadow_update,
            )
            self._mqtt = conn
            self._mqtt_cred_key = (
                str(aidot_cfg.get("user_id") or mqtt_user),
                str(aidot_cfg.get("region") or ""),
            )
            self._announced_connect = False
            return conn

    async def close_mqtt(self) -> None:
        async with self._mqtt_lock:
            conn = self._mqtt
            self._mqtt = None
            self._mqtt_cred_key = None
            self._announced_connect = False
        if conn is not None:
            await asyncio.to_thread(conn.close)

    def _build_mqtt_envelope(
        self,
        *,
        method: str,
        user_id: str,
        client_id: str,
        device_id: str,
        device_meta: Dict[str, Any],
        attr: Any,
    ) -> Tuple[str, str, str]:
        direct_id = str(device_meta.get("direct_id") or "").strip()
        parent_id = direct_id or str(device_meta.get("parent_id") or "").strip()
        dev_pwd = str(device_meta.get("password") or "")
        seq = self._next_seq()

        inner: Dict[str, Any] = {
            "devId": device_id,
            "userId": str(user_id),
            "attr": attr,
        }
        if parent_id:
            inner["parentId"] = parent_id
        if dev_pwd:
            inner["password"] = dev_pwd

        envelope = {
            "id": device_id,
            "method": method,
            "service": "device",
            "seq": seq,
            "tst": int(time.time() * 1000),
            "clientId": client_id,
            "srcAddr": f"0.{user_id}",
            "payload": inner,
        }
        topic_target = direct_id or device_id
        pub_topic = f"iot/v1/c/{topic_target}/device/{method}"
        return pub_topic, json.dumps(envelope), seq

    async def send_cloud_set_attr(
        self,
        aidot_cfg: Dict[str, Any],
        device_id: str,
        device_meta: Dict[str, Any],
        attr: Dict[str, Any],
        *,
        ack_timeout: float = 1.2,
    ) -> Tuple[bool, Optional[str]]:
        """Publish `setDevAttrReq` over AiDot Cloud MQTT with automatic auth recovery."""
        for attempt in range(2):
            conn = await self._get_mqtt(aidot_cfg, force_rebuild=(attempt > 0))
            user_id = str(aidot_cfg.get("user_id") or conn.username)
            pub_topic, payload_str, seq = self._build_mqtt_envelope(
                method="setDevAttrReq",
                user_id=user_id,
                client_id=conn.client_id,
                device_id=device_id,
                device_meta=device_meta,
                attr=attr,
            )
            sub_topics = [
                f"iot/v1/c/{user_id}/#",
                f"iot/v1/cb/{user_id}/#",
                f"iot/v1/cb/{device_id}/#",
            ]
            ok, _msgs, err = await asyncio.to_thread(
                conn.publish_and_collect_sync,
                pub_topic,
                payload_str,
                sub_topics,
                match_seq=seq,
                ack_timeout=ack_timeout,
            )
            if ok:
                # Optimistically update local shadow
                self._on_shadow_update(device_id, attr)
                return True, None
            if err == "mqtt_auth_refused" and attempt == 0:
                logger.info("AiDot MQTT credentials rotated; re-authenticating and retrying.")
                await self.login(aidot_cfg, force=True)
                continue
            return False, err or "mqtt_send_failed"
        return False, "mqtt_auth_refused"

    async def fetch_cloud_device_attr(
        self,
        aidot_cfg: Dict[str, Any],
        device_id: str,
        device_meta: Dict[str, Any],
        *,
        timeout: float = 1.5,
    ) -> Optional[Dict[str, Any]]:
        """Query live bulb attributes over Cloud MQTT (`getDevAttrReq`), returning raw attr dict."""
        conn = await self._get_mqtt(aidot_cfg)
        user_id = str(aidot_cfg.get("user_id") or conn.username)
        pub_topic, payload_str, seq = self._build_mqtt_envelope(
            method="getDevAttrReq",
            user_id=user_id,
            client_id=conn.client_id,
            device_id=device_id,
            device_meta=device_meta,
            attr=["OnOff", "Dimming", "RGBW", "CCT"],
        )
        sub_topics = [
            f"iot/v1/c/{user_id}/#",
            f"iot/v1/cb/{user_id}/#",
            f"iot/v1/cb/{device_id}/#",
        ]
        ok, msgs, _err = await asyncio.to_thread(
            conn.publish_and_collect_sync,
            pub_topic,
            payload_str,
            sub_topics,
            match_seq=seq,
            ack_timeout=timeout,
        )
        if ok:
            for item in msgs:
                data = item.get("data") if isinstance(item, dict) else None
                if not isinstance(data, dict):
                    continue
                inner = data.get("payload")
                if isinstance(inner, dict) and isinstance(inner.get("attr"), dict):
                    msg_dev = str(inner.get("devId") or data.get("id") or data.get("deviceId") or "")
                    if not msg_dev or msg_dev == device_id:
                        self._on_shadow_update(device_id, inner["attr"])
                        return dict(inner["attr"])
        return dict(self._shadow_attrs[device_id]) if device_id in self._shadow_attrs else None

    async def send_lan_attr(
        self,
        aidot_cfg: Dict[str, Any],
        device_id: str,
        device_meta: Dict[str, Any],
        attr: Any,
        *,
        method: str = "setDevAttrReq",
        timeout: float = 1.8,
    ) -> Tuple[bool, Optional[Dict[str, Any]], Optional[str]]:
        """Direct local LAN TCP:10000 control for AiDot Wi-Fi bulbs on the same network."""
        ip_addr = str(device_meta.get("ip_address") or "").strip()
        if not _is_valid_ipv4(ip_addr):
            return False, None, "no_lan_ip"

        aes_key_str = str(device_meta.get("aes_key") or "")
        aes_key: Optional[bytes] = None
        if aes_key_str:
            buf = bytearray(16)
            raw_k = aes_key_str.encode("utf-8")[:16]
            buf[: len(raw_k)] = raw_k
            aes_key = bytes(buf)

        def _pack(msg_obj: Dict[str, Any], msg_type: int = 1) -> bytes:
            raw = json.dumps(msg_obj).encode("utf-8")
            body = _aes_ecb_encrypt(raw, aes_key) if aes_key else raw
            return struct.pack(">Hhi", 0x1EED, msg_type, len(body)) + body

        async def _recv(reader: asyncio.StreamReader) -> Dict[str, Any]:
            header = await asyncio.wait_for(reader.readexactly(8), timeout=timeout)
            _magic, _mtype, body_size = struct.unpack(">HHI", header)
            body = await asyncio.wait_for(reader.readexactly(body_size), timeout=timeout)
            raw_json = _aes_ecb_decrypt(body, aes_key).decode("utf-8") if aes_key else body.decode("utf-8")
            return json.loads(raw_json)

        user_id = str(aidot_cfg.get("user_id") or "")
        dev_pwd = str(device_meta.get("password") or "")
        simple_ver = device_meta.get("simple_version")

        writer: Optional[asyncio.StreamWriter] = None
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(ip_addr, 10000), timeout=timeout
            )
            login_req = {
                "service": "device",
                "method": "loginReq",
                "seq": str(int(time.time() * 1000))[-9:],
                "srcAddr": user_id,
                "deviceId": device_id,
                "payload": {
                    "userId": user_id,
                    "password": dev_pwd,
                    "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f"),
                    "ascNumber": 1,
                },
            }
            writer.write(_pack(login_req, 1))
            await asyncio.wait_for(writer.drain(), timeout=timeout)
            login_resp = await _recv(reader)
            ack_code = (login_resp.get("ack") or {}).get("code")
            if ack_code != 200:
                return False, None, f"lan_login_rejected_{ack_code}"

            asc_num = int(((login_resp.get("payload") or {}).get("ascNumber") or 0)) + 1
            seq = self._next_seq()
            if simple_ver is not None:
                action_req = {
                    "method": method,
                    "service": "device",
                    "clientId": f"zph-{user_id}",
                    "srcAddr": f"0.{user_id}",
                    "seq": seq,
                    "tst": int(time.time() * 1000),
                    "deviceId": device_id,
                    "payload": {
                        "devId": device_id,
                        "parentId": device_id,
                        "userId": user_id,
                        "password": dev_pwd,
                        "attr": attr,
                        "channel": "tcp",
                        "ascNumber": asc_num,
                    },
                }
            else:
                action_req = {
                    "method": method,
                    "service": "device",
                    "srcAddr": f"0.{user_id}",
                    "seq": seq,
                    "tst": int(time.time() * 1000),
                    "deviceId": device_id,
                    "payload": {
                        "attr": attr,
                        "channel": "tcp",
                        "ascNumber": asc_num,
                    },
                }
            writer.write(_pack(action_req, 1))
            await asyncio.wait_for(writer.drain(), timeout=timeout)
            try:
                resp_data = await _recv(reader)
                inner_attr = (resp_data.get("payload") or {}).get("attr")
                if isinstance(inner_attr, dict):
                    self._on_shadow_update(device_id, inner_attr)
                return True, (inner_attr if isinstance(inner_attr, dict) else None), None
            except asyncio.TimeoutError:
                # Set commands are often fire-and-forget on LAN
                if method == "setDevAttrReq":
                    if isinstance(attr, dict):
                        self._on_shadow_update(device_id, attr)
                    return True, None, None
                return False, None, "lan_read_timeout"
        except Exception as exc:
            return False, None, str(exc)
        finally:
            if writer is not None:
                try:
                    writer.close()
                    await writer.wait_closed()
                except Exception:
                    pass

    async def set_device_attributes(
        self,
        aidot_cfg: Dict[str, Any],
        device_id: str,
        device_meta: Dict[str, Any],
        attr: Dict[str, Any],
    ) -> Tuple[bool, str, Optional[str]]:
        """Send bulb attributes via configured transport (`cloud` | `auto` | `lan`)."""
        transport = str(aidot_cfg.get("transport") or "cloud").strip().lower()
        if transport == "lan":
            ok, _resp, err = await self.send_lan_attr(
                aidot_cfg, device_id, device_meta, attr, method="setDevAttrReq"
            )
            return ok, "lan", err

        if transport == "auto" and _is_valid_ipv4(str(device_meta.get("ip_address") or "")):
            ok, _resp, _err = await self.send_lan_attr(
                aidot_cfg, device_id, device_meta, attr, method="setDevAttrReq", timeout=1.0
            )
            if ok:
                return True, "lan", None

        ok, err = await self.send_cloud_set_attr(aidot_cfg, device_id, device_meta, attr)
        return ok, "cloud", err

    async def fetch_fresh_device_states(
        self,
        aidot_cfg: Dict[str, Any],
        device_ids: List[str],
        metadata_map: Dict[str, Dict[str, Any]],
    ) -> Dict[str, Dict[str, Any]]:
        """Read current live attributes for target bulbs (Cloud REST shadow + MQTT/LAN fallback)."""
        result: Dict[str, Dict[str, Any]] = {}
        house_ids = sorted(
            {
                str((metadata_map.get(did) or {}).get("house_id") or "")
                for did in device_ids
                if (metadata_map.get(did) or {}).get("house_id")
            }
        )
        # 1. Fetch fresh REST shadow for each house containing target bulbs
        for hid in house_ids:
            try:
                devs_raw = await self.api_get(aidot_cfg, f"/devices?houseId={hid}")
                devs_list = (
                    devs_raw
                    if isinstance(devs_raw, list)
                    else (devs_raw.get("data") if isinstance(devs_raw, dict) else [])
                )
                if isinstance(devs_list, list):
                    for dev in devs_list:
                        if not isinstance(dev, dict):
                            continue
                        did = str(dev.get("id") or "")
                        if did in device_ids:
                            props = dev.get("properties") if isinstance(dev.get("properties"), dict) else {}
                            if props:
                                self._on_shadow_update(did, props)
                                result[did] = parse_aidot_properties(props)
            except Exception as exc:
                logger.debug("AiDot REST state fetch failed for house %s: %s", hid, exc)

        # 2. Fill any missing bulbs via LAN or Cloud MQTT getDevAttrReq / live shadow cache
        transport = str(aidot_cfg.get("transport") or "cloud").strip().lower()
        for did in device_ids:
            parsed = result.get(did)
            if parsed and parsed.get("on") is not None:
                continue
            meta = metadata_map.get(did) or {}
            attr_dict: Optional[Dict[str, Any]] = None
            if transport == "lan":
                ok, lan_attr, _ = await self.send_lan_attr(
                    aidot_cfg,
                    did,
                    meta,
                    ["OnOff", "Dimming", "RGBW", "CCT"],
                    method="getDevAttrReq",
                )
                if ok and lan_attr:
                    attr_dict = lan_attr
            else:
                try:
                    attr_dict = await self.fetch_cloud_device_attr(aidot_cfg, did, meta, timeout=1.2)
                except Exception as exc:
                    logger.debug("AiDot MQTT getDevAttrReq failed for %s: %s", did, exc)
            if attr_dict:
                result[did] = parse_aidot_properties(attr_dict)
            elif did in self._shadow_attrs:
                result[did] = parse_aidot_properties(self._shadow_attrs[did])

        return result
