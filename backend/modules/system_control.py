"""Module B: Local System & Workspace Control (OS ops, watchdog file watcher, screen vision)."""

from __future__ import annotations

import asyncio
import base64
import io
import logging
import os
import shlex
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from backend.core.router import ToolSpec
from backend.modules import BaseModule

logger = logging.getLogger("zephaniah.system_control")


class _WorkspaceEventHandler(FileSystemEventHandler):
    """Bridges watchdog filesystem notifications onto Zephaniah's async EventBus."""

    def __init__(self, loop: asyncio.AbstractEventLoop, emit_fn: Any, root: str) -> None:
        self._loop = loop
        self._emit_fn = emit_fn
        self._root = root

    def on_any_event(self, event: FileSystemEvent) -> None:
        if event.is_directory:
            return
        src = str(event.src_path)
        if any(seg in src for seg in ("/.git/", "/node_modules/", "/__pycache__/", "/.venv/")):
            return
        payload = {
            "event_type": event.event_type,
            "path": src,
            "watched_root": self._root,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        try:
            asyncio.run_coroutine_threadsafe(self._emit_fn("workspace_file_event", payload), self._loop)
        except Exception:
            pass


class SystemControlModule(BaseModule):
    """Handles safe local file operations, folder watching, diagnostics, and screen vision."""

    module_name = "system_control"

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._observer: Optional[Observer] = None
        self._watched_dirs: Dict[str, Any] = {}

    def get_tools(self) -> List[ToolSpec]:
        return [
            ToolSpec(
                name="search_local_files",
                module=self.module_name,
                description="Search local workspace directories by filename glob or text snippet.",
                parameters={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Filename pattern or text substring."},
                        "directory": {"type": "string", "description": "Optional root directory to search."},
                        "limit": {"type": "integer", "description": "Max matching files (default 20)."},
                    },
                    "required": ["query"],
                },
                handler=self.search_local_files,
                default_tier=1,
            ),
            ToolSpec(
                name="watch_directory",
                module=self.module_name,
                description="Attach a real-time watchdog filesystem observer to a local project folder.",
                parameters={
                    "type": "object",
                    "properties": {
                        "directory": {"type": "string", "description": "Absolute or workspace-relative directory path."},
                    },
                    "required": ["directory"],
                },
                handler=self.watch_directory,
                default_tier=2,
            ),
            ToolSpec(
                name="list_watched_directories",
                module=self.module_name,
                description="List all directories currently monitored by the local watchdog observer.",
                parameters={"type": "object", "properties": {}},
                handler=self.list_watched_directories,
                default_tier=1,
            ),
            ToolSpec(
                name="run_safe_diagnostic",
                module=self.module_name,
                description="Run an allowlisted read-only OS diagnostic command (e.g., uptime, df -h, git status, ls).",
                parameters={
                    "type": "object",
                    "properties": {
                        "command": {"type": "string", "description": "Diagnostic command starting with an allowlisted binary."},
                        "cwd": {"type": "string", "description": "Optional working directory."},
                    },
                    "required": ["command"],
                },
                handler=self.run_safe_diagnostic,
                default_tier=1,
            ),
            ToolSpec(
                name="create_local_note",
                module=self.module_name,
                description="Create or update a structured local markdown note inside the Zephaniah workspace notes folder.",
                parameters={
                    "type": "object",
                    "properties": {
                        "filename": {"type": "string", "description": "Note filename (e.g. architecture-notes.md)."},
                        "content": {"type": "string", "description": "Markdown body."},
                    },
                    "required": ["filename", "content"],
                },
                handler=self.create_local_note,
                default_tier=2,
            ),
            ToolSpec(
                name="launch_application",
                module=self.module_name,
                description="Launch a local desktop application or open a target URI/file on the user's machine.",
                parameters={
                    "type": "object",
                    "properties": {
                        "target": {"type": "string", "description": "Application executable name or file/URL to open."},
                    },
                    "required": ["target"],
                },
                handler=self.launch_application,
                default_tier=2,
            ),
            ToolSpec(
                name="capture_screen_context",
                module=self.module_name,
                description="Capture an on-demand screenshot for Gemini Vision context analysis.",
                parameters={
                    "type": "object",
                    "properties": {
                        "reason": {"type": "string", "description": "Optional reason for inspecting the active screen."},
                    },
                },
                handler=self.capture_screen_context,
                default_tier=1,
            ),
            ToolSpec(
                name="execute_shell_command",
                module=self.module_name,
                description="[Tier 3] Execute an arbitrary shell command after explicit voice or HUD confirmation.",
                parameters={
                    "type": "object",
                    "properties": {
                        "command": {"type": "string", "description": "Shell command to execute."},
                        "cwd": {"type": "string", "description": "Optional working directory."},
                    },
                    "required": ["command"],
                },
                handler=self.execute_shell_command,
                default_tier=3,
            ),
            ToolSpec(
                name="delete_local_path",
                module=self.module_name,
                description="[Tier 3] Delete a local file inside an allowed workspace after explicit confirmation.",
                parameters={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "File path to delete."},
                    },
                    "required": ["path"],
                },
                handler=self.delete_local_path,
                default_tier=3,
            ),
        ]

    async def shutdown(self) -> None:
        if self._observer is not None:
            self._observer.stop()
            self._observer.join(timeout=2.0)
            self._observer = None

    def _resolve_dir(self, directory: Optional[str]) -> Path:
        if not directory:
            return self.settings.allowed_workspaces[0]
        p = Path(directory).expanduser()
        if not p.is_absolute():
            p = (self.settings.allowed_workspaces[0] / p).resolve()
        return p.resolve()

    async def search_local_files(
        self, query: str, directory: Optional[str] = None, limit: int = 20
    ) -> Dict[str, Any]:
        root = self._resolve_dir(directory)
        if not root.exists():
            return {"matches": [], "root": str(root), "summary": f"Directory '{root}' does not exist."}

        q_lower = query.lower()
        matches: List[Dict[str, Any]] = []
        skip_dirs = {".git", "node_modules", "__pycache__", ".venv", "target", "dist"}

        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in skip_dirs]
            for fname in filenames:
                fpath = Path(dirpath) / fname
                hit_reason = None
                if q_lower in fname.lower():
                    hit_reason = "filename"
                elif fpath.suffix.lower() in {".py", ".ts", ".tsx", ".md", ".yaml", ".yml", ".json", ".txt"}:
                    try:
                        if fpath.stat().st_size <= 250_000:
                            text = fpath.read_text(encoding="utf-8", errors="ignore")
                            if q_lower in text.lower():
                                hit_reason = "content"
                    except OSError:
                        pass
                if hit_reason:
                    matches.append(
                        {
                            "path": str(fpath),
                            "relative_path": str(fpath.relative_to(root)),
                            "match_type": hit_reason,
                        }
                    )
                    if len(matches) >= limit:
                        break
            if len(matches) >= limit:
                break

        return {
            "root": str(root),
            "query": query,
            "matches": matches,
            "summary": f"Located {len(matches)} file(s) matching '{query}' under {root.name}.",
        }

    async def watch_directory(self, directory: str) -> Dict[str, Any]:
        target = self._resolve_dir(directory)
        if not target.exists() or not target.is_dir():
            return {"ok": False, "summary": f"Cannot watch '{target}': directory not found."}

        key = str(target)
        if key in self._watched_dirs:
            return {"directory": key, "already_watched": True, "summary": f"Already monitoring '{key}'."}

        if self._observer is None:
            self._observer = Observer()
            self._observer.start()

        loop = asyncio.get_running_loop()
        handler = _WorkspaceEventHandler(loop=loop, emit_fn=self.events.emit, root=key)
        watch = self._observer.schedule(handler, key, recursive=True)
        self._watched_dirs[key] = {
            "watch": watch,
            "started_at": datetime.now(timezone.utc).isoformat(),
        }
        self.memory.upsert_entity("workspace", target.name, description=f"Watched directory {key}", attributes={"path": key})
        return {
            "directory": key,
            "watched_count": len(self._watched_dirs),
            "summary": f"Watchdog observer active on '{key}'.",
        }

    async def list_watched_directories(self) -> Dict[str, Any]:
        items = [
            {"directory": path, "started_at": meta["started_at"]}
            for path, meta in self._watched_dirs.items()
        ]
        return {
            "directories": items,
            "count": len(items),
            "summary": f"Monitoring {len(items)} local workspace directory/directories.",
        }

    async def run_safe_diagnostic(self, command: str, cwd: Optional[str] = None) -> Dict[str, Any]:
        tokens = shlex.split(command)
        if not tokens:
            raise ValueError("Empty diagnostic command.")
        executable = Path(tokens[0]).name
        if executable not in self.router.allowed_diagnostic_commands:
            raise PermissionError(
                f"Command '{executable}' is not in the Tier 1 diagnostic allowlist. Use 'execute_shell_command' (Tier 3) instead."
            )
        work_dir = self._resolve_dir(cwd)
        proc = await asyncio.to_thread(
            subprocess.run,
            tokens,
            cwd=str(work_dir),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        return {
            "command": command,
            "cwd": str(work_dir),
            "returncode": proc.returncode,
            "stdout": proc.stdout[:4000],
            "stderr": proc.stderr[:1000],
            "summary": f"`{command}` exited {proc.returncode}: {(proc.stdout.strip().splitlines() or ['ok'])[0][:140]}",
        }

    async def create_local_note(self, filename: str, content: str) -> Dict[str, Any]:
        safe_name = Path(filename).name
        if not safe_name.endswith(".md"):
            safe_name += ".md"
        notes_dir = self.settings.allowed_workspaces[0] / "data" / "notes"
        notes_dir.mkdir(parents=True, exist_ok=True)
        target = notes_dir / safe_name
        target.write_text(content, encoding="utf-8")
        return {
            "path": str(target),
            "bytes": len(content.encode("utf-8")),
            "summary": f"Saved local note '{safe_name}' ({len(content)} chars).",
        }

    async def launch_application(self, target: str) -> Dict[str, Any]:
        exe = shutil.which(target)
        if not os.environ.get("DISPLAY") and sys.platform.startswith("linux") and not exe:
            return {
                "launched": False,
                "target": target,
                "summary": f"Headless environment detected; cannot open desktop GUI target '{target}'.",
            }
        if exe:
            subprocess.Popen([exe], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return {"launched": True, "target": exe, "summary": f"Launched '{target}'."}
        opener = "open" if sys.platform == "darwin" else "xdg-open"
        if shutil.which(opener) and os.environ.get("DISPLAY"):
            subprocess.Popen([opener, target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return {"launched": True, "target": target, "summary": f"Opened '{target}' via {opener}."}
        return {
            "launched": False,
            "target": target,
            "summary": f"Application '{target}' is not installed or no GUI display is attached.",
        }

    async def capture_screen_context(self, reason: str = "context inspection") -> Dict[str, Any]:
        # Attempt desktop screen grab via mss when display is available
        try:
            import mss  # type: ignore
            from PIL import Image

            with mss.mss() as sct:
                monitor = sct.monitors[1]
                raw = sct.grab(monitor)
                img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
                img.thumbnail((1280, 720))
                buf = io.BytesIO()
                img.save(buf, format="JPEG", quality=72)
                b64 = base64.b64encode(buf.getvalue()).decode("ascii")
                self.memory.working.last_screen_summary = f"Captured live display ({img.width}x{img.height}) for {reason}."
                return {
                    "captured": True,
                    "width": img.width,
                    "height": img.height,
                    "image_base64_preview_len": len(b64),
                    "summary": self.memory.working.last_screen_summary,
                }
        except Exception as exc:
            msg = (
                f"Live screen capture unavailable in current display environment ({exc.__class__.__name__}). "
                "Attach an image frame from the HUD Vision button or desktop Tauri shell."
            )
            self.memory.working.last_screen_summary = msg
            return {"captured": False, "summary": msg}

    async def execute_shell_command(self, command: str, cwd: Optional[str] = None) -> Dict[str, Any]:
        """Tier 3 gated command execution — only invoked after explicit user approval."""
        work_dir = self._resolve_dir(cwd)
        proc = await asyncio.to_thread(
            subprocess.run,
            command,
            shell=True,
            cwd=str(work_dir),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        return {
            "command": command,
            "cwd": str(work_dir),
            "returncode": proc.returncode,
            "stdout": proc.stdout[:4000],
            "stderr": proc.stderr[:1500],
            "summary": f"Executed Tier 3 shell command `{command}` (exit {proc.returncode}).",
        }

    async def delete_local_path(self, path: str) -> Dict[str, Any]:
        """Tier 3 gated file deletion — constrained within allowed workspaces."""
        target = Path(path).expanduser().resolve()
        allowed = any(
            str(target).startswith(str(ws.resolve())) for ws in self.settings.allowed_workspaces
        )
        if not allowed:
            raise PermissionError(f"Refused to delete '{target}': outside allowed workspaces.")
        if not target.exists():
            return {"deleted": False, "path": str(target), "summary": f"Path '{target}' does not exist."}
        if target.is_dir():
            raise IsADirectoryError("Use explicit recursive tooling to remove directories; file-only deletion permitted.")
        target.unlink()
        return {"deleted": True, "path": str(target), "summary": f"Deleted local file '{target.name}'."}
