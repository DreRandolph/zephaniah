"""Module C: Developer & Build Co-Pilot (Git telemetry, GitHub watcher, project milestones)."""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

from backend.core.router import ToolSpec
from backend.modules import BaseModule


class DevStudioModule(BaseModule):
    """Monitors git repositories, GitHub PR/CI status, and project architecture milestones."""

    module_name = "dev_studio"

    def get_tools(self) -> List[ToolSpec]:
        return [
            ToolSpec(
                name="git_status_summary",
                module=self.module_name,
                description="Inspect current branch, ahead/behind state, and uncommitted files for a local repository.",
                parameters={
                    "type": "object",
                    "properties": {
                        "repo_path": {"type": "string", "description": "Optional repository directory path."},
                        "project_name": {"type": "string", "description": "Optional registered project name."},
                    },
                },
                handler=self.git_status_summary,
                default_tier=1,
            ),
            ToolSpec(
                name="git_diff_inspect",
                module=self.module_name,
                description="Inspect concise git diff statistics and modified lines in a local repository.",
                parameters={
                    "type": "object",
                    "properties": {
                        "repo_path": {"type": "string"},
                        "staged": {"type": "boolean", "description": "Inspect staged diff if true."},
                    },
                },
                handler=self.git_diff_inspect,
                default_tier=1,
            ),
            ToolSpec(
                name="check_github_repo_status",
                module=self.module_name,
                description="Query GitHub API for open pull requests and recent Actions workflow runs.",
                parameters={
                    "type": "object",
                    "properties": {
                        "repository": {"type": "string", "description": "Repository in owner/repo format."},
                    },
                    "required": ["repository"],
                },
                handler=self.check_github_repo_status,
                default_tier=1,
            ),
            ToolSpec(
                name="list_project_milestones",
                module=self.module_name,
                description="List tracked milestones and engineering tasks for a project.",
                parameters={
                    "type": "object",
                    "properties": {
                        "project_name": {"type": "string"},
                    },
                },
                handler=self.list_project_milestones,
                default_tier=1,
            ),
            ToolSpec(
                name="create_project_milestone",
                module=self.module_name,
                description="Add an actionable architecture or build milestone to a tracked project.",
                parameters={
                    "type": "object",
                    "properties": {
                        "project_name": {"type": "string"},
                        "title": {"type": "string"},
                        "description": {"type": "string"},
                        "priority": {"type": "string", "enum": ["high", "medium", "low"]},
                        "due_at": {"type": "string"},
                    },
                    "required": ["project_name", "title"],
                },
                handler=self.create_project_milestone,
                default_tier=2,
            ),
            ToolSpec(
                name="update_milestone_status",
                module=self.module_name,
                description="Update the status of a project milestone (pending, in_progress, completed, blocked).",
                parameters={
                    "type": "object",
                    "properties": {
                        "milestone_id_or_title": {"type": "string"},
                        "status": {"type": "string", "enum": ["pending", "in_progress", "completed", "blocked"]},
                    },
                    "required": ["milestone_id_or_title", "status"],
                },
                handler=self.update_milestone_status,
                default_tier=2,
            ),
            ToolSpec(
                name="git_stage_files",
                module=self.module_name,
                description="Stage specific local files (or all changes) with `git add`.",
                parameters={
                    "type": "object",
                    "properties": {
                        "repo_path": {"type": "string"},
                        "paths": {"type": "array", "items": {"type": "string"}},
                    },
                },
                handler=self.git_stage_files,
                default_tier=2,
            ),
            ToolSpec(
                name="git_commit_and_push",
                module=self.module_name,
                description="[Tier 3] Create a git commit and push to the remote repository after explicit approval.",
                parameters={
                    "type": "object",
                    "properties": {
                        "repo_path": {"type": "string"},
                        "message": {"type": "string"},
                        "remote": {"type": "string"},
                        "branch": {"type": "string"},
                    },
                    "required": ["message"],
                },
                handler=self.git_commit_and_push,
                default_tier=3,
            ),
            ToolSpec(
                name="trigger_deployment_webhook",
                module=self.module_name,
                description="[Tier 3] Trigger an external deployment webhook for a registered project after explicit approval.",
                parameters={
                    "type": "object",
                    "properties": {
                        "project_name": {"type": "string"},
                        "environment": {"type": "string"},
                        "webhook_url": {"type": "string"},
                    },
                    "required": ["project_name"],
                },
                handler=self.trigger_deployment_webhook,
                default_tier=3,
            ),
        ]

    def _resolve_repo(self, repo_path: Optional[str] = None, project_name: Optional[str] = None) -> Path:
        if project_name:
            ent = self.memory.get_entity_by_name("project", project_name)
            if ent and ent.get("attributes", {}).get("local_path"):
                return Path(ent["attributes"]["local_path"]).expanduser().resolve()
        if repo_path:
            p = Path(repo_path).expanduser()
            return p.resolve() if p.is_absolute() else (self.settings.allowed_workspaces[0] / p).resolve()
        return self.settings.allowed_workspaces[0]

    async def _run_git(self, repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
        return await asyncio.to_thread(
            subprocess.run,
            ["git", *args],
            cwd=str(repo),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )

    async def git_status_summary(
        self, repo_path: Optional[str] = None, project_name: Optional[str] = None
    ) -> Dict[str, Any]:
        repo = self._resolve_repo(repo_path=repo_path, project_name=project_name)
        if not repo.exists():
            return {"is_git_repo": False, "repo_path": str(repo), "summary": f"Path '{repo}' not found."}

        proc = await self._run_git(repo, "status", "--porcelain", "-b")
        if proc.returncode != 0:
            return {
                "is_git_repo": False,
                "repo_path": str(repo),
                "changed_count": 0,
                "summary": f"Directory '{repo.name}' is not an initialized git repository.",
            }

        lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
        branch_line = lines[0][3:] if lines and lines[0].startswith("## ") else "detached"
        changes = lines[1:] if len(lines) > 1 else []
        summary = (
            f"Repo '{repo.name}' on `{branch_line}`: clean working tree."
            if not changes
            else f"Repo '{repo.name}' on `{branch_line}`: {len(changes)} uncommitted change(s)."
        )
        return {
            "is_git_repo": True,
            "repo_path": str(repo),
            "branch": branch_line,
            "changed_count": len(changes),
            "changes": changes[:30],
            "summary": summary,
        }

    async def git_diff_inspect(self, repo_path: Optional[str] = None, staged: bool = False) -> Dict[str, Any]:
        repo = self._resolve_repo(repo_path=repo_path)
        args = ["diff", "--stat"]
        if staged:
            args.insert(1, "--cached")
        stat_proc = await self._run_git(repo, *args)
        if stat_proc.returncode != 0:
            return {"ok": False, "summary": f"Unable to inspect git diff in '{repo}'."}
        patch_args = ["diff", "--cached"] if staged else ["diff"]
        patch_proc = await self._run_git(repo, *patch_args)
        return {
            "repo_path": str(repo),
            "staged": staged,
            "stat": stat_proc.stdout.strip(),
            "diff_preview": patch_proc.stdout[:3000],
            "summary": stat_proc.stdout.strip().splitlines()[-1] if stat_proc.stdout.strip() else "No diff detected.",
        }

    async def check_github_repo_status(self, repository: str) -> Dict[str, Any]:
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "Zephaniah-AI-OS"}
        if self.settings.github_token:
            headers["Authorization"] = f"Bearer {self.settings.github_token}"

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                prs_resp = await client.get(
                    f"https://api.github.com/repos/{repository}/pulls",
                    params={"state": "open", "per_page": 5},
                    headers=headers,
                )
                runs_resp = await client.get(
                    f"https://api.github.com/repos/{repository}/actions/runs",
                    params={"per_page": 3},
                    headers=headers,
                )
            prs = (
                [{"number": p["number"], "title": p["title"], "user": p["user"]["login"]} for p in prs_resp.json()]
                if prs_resp.status_code == 200 and isinstance(prs_resp.json(), list)
                else []
            )
            runs_json = runs_resp.json() if runs_resp.status_code == 200 else {}
            runs = [
                {"name": r["name"], "status": r["status"], "conclusion": r["conclusion"]}
                for r in runs_json.get("workflow_runs", [])[:3]
            ]
            return {
                "repository": repository,
                "open_prs": prs,
                "recent_runs": runs,
                "summary": f"GitHub `{repository}`: {len(prs)} open PR(s), {len(runs)} recent workflow run(s).",
            }
        except Exception as exc:
            return {
                "repository": repository,
                "open_prs": [],
                "recent_runs": [],
                "summary": f"GitHub telemetry unreachable for `{repository}` ({exc.__class__.__name__}).",
            }

    async def list_project_milestones(self, project_name: Optional[str] = None) -> Dict[str, Any]:
        milestones = self.memory.list_tasks(project_name=project_name, only_milestones=True)
        return {
            "project_name": project_name,
            "milestones": milestones,
            "count": len(milestones),
            "summary": f"Found {len(milestones)} tracked milestone(s)" + (f" for '{project_name}'." if project_name else "."),
        }

    async def create_project_milestone(
        self,
        project_name: str,
        title: str,
        description: str = "",
        priority: str = "high",
        due_at: Optional[str] = None,
    ) -> Dict[str, Any]:
        ms = self.memory.create_task(
            title=title,
            description=description,
            project_name=project_name,
            priority=priority,
            due_at=due_at,
            is_milestone=True,
        )
        await self.events.emit("memory_updated", {"kind": "milestone_created", "milestone": ms})
        return {
            "milestone": ms,
            "summary": f"Created milestone '{title}' under project '{project_name}'.",
        }

    async def update_milestone_status(self, milestone_id_or_title: str, status: str) -> Dict[str, Any]:
        updated = self.memory.update_task_status(milestone_id_or_title, status)
        if not updated:
            return {"updated": False, "summary": f"Milestone '{milestone_id_or_title}' not found."}
        await self.events.emit("memory_updated", {"kind": "milestone_updated", "milestone": updated})
        return {
            "updated": True,
            "milestone": updated,
            "summary": f"Milestone '{updated['title']}' marked as {status}.",
        }

    async def git_stage_files(
        self, repo_path: Optional[str] = None, paths: Optional[List[str]] = None
    ) -> Dict[str, Any]:
        repo = self._resolve_repo(repo_path=repo_path)
        targets = paths or ["."]
        proc = await self._run_git(repo, "add", *targets)
        return {
            "repo_path": str(repo),
            "staged_targets": targets,
            "returncode": proc.returncode,
            "stderr": proc.stderr.strip(),
            "summary": f"Staged {', '.join(targets)} in '{repo.name}' (exit {proc.returncode}).",
        }

    async def git_commit_and_push(
        self,
        message: str,
        repo_path: Optional[str] = None,
        remote: str = "origin",
        branch: Optional[str] = None,
    ) -> Dict[str, Any]:
        repo = self._resolve_repo(repo_path=repo_path)
        commit_proc = await self._run_git(repo, "commit", "-m", message)
        if commit_proc.returncode != 0:
            return {
                "committed": False,
                "pushed": False,
                "stderr": commit_proc.stderr.strip() or commit_proc.stdout.strip(),
                "summary": f"Git commit halted: {(commit_proc.stderr or commit_proc.stdout).strip()[:140]}",
            }
        push_args = ["push", remote] + ([branch] if branch else [])
        push_proc = await self._run_git(repo, *push_args)
        return {
            "committed": True,
            "pushed": push_proc.returncode == 0,
            "stdout": push_proc.stdout.strip(),
            "stderr": push_proc.stderr.strip(),
            "summary": (
                f"Committed and pushed '{message}' to {remote}."
                if push_proc.returncode == 0
                else f"Committed locally, but push to {remote} returned {push_proc.returncode}: {push_proc.stderr.strip()[:120]}"
            ),
        }

    async def trigger_deployment_webhook(
        self,
        project_name: str,
        environment: str = "production",
        webhook_url: Optional[str] = None,
    ) -> Dict[str, Any]:
        if webhook_url:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(
                    webhook_url,
                    json={"project": project_name, "environment": environment, "triggered_by": "zephaniah"},
                )
            return {
                "dispatched": resp.is_success,
                "status_code": resp.status_code,
                "summary": f"Deployment webhook for '{project_name}' ({environment}) returned HTTP {resp.status_code}.",
            }
        return {
            "dispatched": True,
            "simulated": True,
            "project_name": project_name,
            "environment": environment,
            "summary": f"Deployment authorization logged for '{project_name}' ({environment}). Attach a webhook_url to execute remotely.",
        }
