"""Real-time EventBus for streaming telemetry, tool logs, and approvals to the HUD."""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections import deque
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Deque, Dict, List, Set

from fastapi import WebSocket

logger = logging.getLogger("zephaniah.events")

SubscriberCallback = Callable[[Dict[str, Any]], Awaitable[None]]


class EventBus:
    """Async pub-sub hub bridging backend subsystems with WebSocket HUD clients."""

    def __init__(self, history_limit: int = 120) -> None:
        self._websockets: Set[WebSocket] = set()
        self._subscribers: Set[SubscriberCallback] = set()
        self._history: Deque[Dict[str, Any]] = deque(maxlen=history_limit)
        self._lock = asyncio.Lock()

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        async with self._lock:
            self._websockets.add(websocket)
        # Replay recent telemetry snapshot so freshly opened HUDs have context
        await websocket.send_json(
            {
                "id": str(uuid.uuid4()),
                "type": "history_sync",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "payload": {"events": list(self._history)},
            }
        )

    async def disconnect(self, websocket: WebSocket) -> None:
        async with self._lock:
            self._websockets.discard(websocket)

    def subscribe(self, callback: SubscriberCallback) -> None:
        self._subscribers.add(callback)

    def unsubscribe(self, callback: SubscriberCallback) -> None:
        self._subscribers.discard(callback)

    @property
    def recent_events(self) -> List[Dict[str, Any]]:
        return list(self._history)

    @property
    def client_count(self) -> int:
        return len(self._websockets)

    async def emit(self, event_type: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Broadcast an event envelope to all connected HUD sockets and listeners."""
        envelope: Dict[str, Any] = {
            "id": str(uuid.uuid4()),
            "type": event_type,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "payload": payload,
        }
        # Avoid flooding history buffer with high-frequency audio_level ticks
        if event_type != "audio_level":
            self._history.append(envelope)

        async with self._lock:
            sockets = list(self._websockets)

        dead_sockets: List[WebSocket] = []
        for ws in sockets:
            try:
                await ws.send_json(envelope)
            except Exception:
                dead_sockets.append(ws)

        if dead_sockets:
            async with self._lock:
                for ws in dead_sockets:
                    self._websockets.discard(ws)

        for callback in list(self._subscribers):
            try:
                await callback(envelope)
            except Exception as exc:  # pragma: no cover - defensive logging
                logger.warning("Event subscriber error on %s: %s", event_type, exc)

        return envelope
