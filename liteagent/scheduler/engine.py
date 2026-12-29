"""SQLite-backed APScheduler and watchfiles folder auto-indexer."""

from __future__ import annotations

import asyncio
import contextlib
from pathlib import Path
from typing import Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from watchfiles import Change, awatch

from liteagent.agent.runtime import AgentRuntime
from liteagent.config import Settings
from liteagent.db import Database
from liteagent.rag.extractor import SUPPORTED_EXTENSIONS
from liteagent.rag.store import RAGStore
from liteagent.scheduler.notifications import NotificationService
from liteagent.security import resolve_safe_path


class ProactiveScheduler:
    """Runs cron jobs with unattended=True HITL enforcement and watches RAG folders."""

    def __init__(
        self,
        *,
        settings: Settings,
        db: Database,
        runtime: AgentRuntime,
        rag_store: RAGStore,
        watch_dirs: list[Path] | None = None,
        notifications: NotificationService | None = None,
    ) -> None:
        self.settings = settings
        self.db = db
        self.runtime = runtime
        self.rag_store = rag_store
        self.notifications = notifications or NotificationService(
            event_bus=runtime.event_bus,
            ntfy_url=settings.ntfy_url,
            db=db,
        )
        self._owns_notifications = notifications is None
        validated_dirs: list[Path] = []
        for d in watch_dirs or []:
            validated_dirs.append(resolve_safe_path(d, settings.workspace_root))
        self.watch_dirs = validated_dirs
        self._scheduler = AsyncIOScheduler()
        self._watch_task: asyncio.Task[None] | None = None
        self._bg_tasks: set[asyncio.Task[Any]] = set()
        self._stop_watch = asyncio.Event()

    async def start(self) -> None:
        """Load persisted scheduled_jobs into APScheduler and start folder watcher."""
        for job in await self.db.list_scheduled_jobs():
            if job.get("enabled"):
                self._register_cron_job(job)
        if not self._scheduler.running:
            self._scheduler.start()

        if self.watch_dirs and (self._watch_task is None or self._watch_task.done()):
            self._stop_watch.clear()
            self._watch_task = asyncio.create_task(self._watch_loop())

    async def close(self) -> None:
        """Stop APScheduler, background job tasks, and watchfiles task cleanly."""
        self._stop_watch.set()
        if self._watch_task is not None and not self._watch_task.done():
            self._watch_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._watch_task
        for task in list(self._bg_tasks):
            if not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        self._bg_tasks.clear()
        if self._scheduler.running:
            self._scheduler.shutdown(wait=False)
        if self._owns_notifications:
            await self.notifications.close()

    def get_next_run_at(self, job_id: str) -> str | None:
        """Return next scheduled fire time in ISO-8601 format if scheduled."""
        ap_job = self._scheduler.get_job(job_id)
        if ap_job is None or ap_job.next_run_time is None:
            return None
        return ap_job.next_run_time.isoformat()

    def _register_cron_job(self, job: dict[str, Any]) -> None:
        trigger = CronTrigger.from_crontab(str(job["cron_expr"]))
        self._scheduler.add_job(
            self.run_job_by_id,
            trigger=trigger,
            id=str(job["id"]),
            kwargs={"job": job},
            replace_existing=True,
        )

    async def add_job(
        self,
        *,
        name: str,
        cron_expr: str,
        prompt: str,
        session_id: str | None = None,
        owner_id: str = "local-owner",
    ) -> dict[str, Any]:
        """Persist a scheduled job (enforcing max_tier_auto=0) and schedule it."""
        CronTrigger.from_crontab(cron_expr)
        job = await self.db.create_scheduled_job(
            name=name,
            cron_expr=cron_expr,
            prompt=prompt,
            session_id=session_id,
            max_tier_auto=0,
            owner_id=owner_id,
        )
        if self._scheduler.running:
            self._register_cron_job(job)
        return job

    async def update_job(
        self,
        job_id: str,
        *,
        name: str | None = None,
        cron_expr: str | None = None,
        prompt: str | None = None,
        enabled: bool | None = None,
        owner_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Update a scheduled job and reschedule/unschedule live (optional owner guard)."""
        existing = await self.db.get_scheduled_job(job_id)
        if existing is None or (
            owner_id is not None and str(existing.get("owner_id") or "") != owner_id
        ):
            return None
        if cron_expr is not None:
            CronTrigger.from_crontab(cron_expr)
        updated = await self.db.update_scheduled_job(
            job_id,
            name=name,
            cron_expr=cron_expr,
            prompt=prompt,
            enabled=enabled,
        )
        if updated is None:
            return None
        if self._scheduler.running:
            if updated.get("enabled"):
                self._register_cron_job(updated)
            elif self._scheduler.get_job(job_id) is not None:
                self._scheduler.remove_job(job_id)
        return updated

    async def delete_job(self, job_id: str, *, owner_id: str | None = None) -> bool:
        """Unschedule and delete a job from SQLite (optional owner guard)."""
        existing = await self.db.get_scheduled_job(job_id)
        if existing is None or (
            owner_id is not None and str(existing.get("owner_id") or "") != owner_id
        ):
            return False
        if self._scheduler.running and self._scheduler.get_job(job_id) is not None:
            self._scheduler.remove_job(job_id)
        return await self.db.delete_scheduled_job(job_id)

    async def trigger_job_now(
        self,
        job_id: str,
        *,
        owner_id: str | None = None,
    ) -> str | None:
        """Run a scheduled job immediately in unattended=True mode and return task_run_id."""
        job = await self.db.get_scheduled_job(job_id)
        if job is None:
            return None
        if owner_id is not None and str(job.get("owner_id") or "") != owner_id:
            return None
        job_owner = str(job.get("owner_id") or "local-owner")

        session_id = job.get("session_id")
        if session_id:
            owned_session = await self.db.get_session(session_id, owner_id=job_owner)
            if owned_session is None:
                session_id = None
        if not session_id:
            sess = await self.db.create_session(
                title=f"Scheduled: {job['name']}",
                active_model=self.settings.model,
                owner_id=job_owner,
            )
            session_id = str(sess["id"])

        loop = asyncio.get_running_loop()
        run_id_fut: asyncio.Future[str] = loop.create_future()
        task = asyncio.create_task(
            self.run_job_by_id(job, session_id_override=session_id, run_id_future=run_id_fut)
        )
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)
        return await asyncio.wait_for(run_id_fut, timeout=5.0)

    async def run_job_by_id(
        self,
        job: dict[str, Any],
        *,
        session_id_override: str | None = None,
        run_id_future: asyncio.Future[str] | None = None,
    ) -> list[str]:
        """Execute a scheduled job with unattended=True (Tier 1/2 pause & alert mobile)."""
        owner_id = str(job.get("owner_id") or "local-owner")
        session_id = session_id_override or job.get("session_id")
        if session_id:
            owned_session = await self.db.get_session(session_id, owner_id=owner_id)
            if owned_session is None:
                session_id = None
        if not session_id:
            sess = await self.db.create_session(
                title=f"Scheduled: {job['name']}",
                active_model=self.settings.model,
                owner_id=owner_id,
            )
            session_id = str(sess["id"])

        await self.db.add_message(session_id, "user", str(job["prompt"]))
        history = await self.db.list_messages(session_id)

        emitted_events: list[str] = []
        final_status = "completed"
        text_chunks: list[str] = []
        task_run_id = ""

        async def _never_disconnected() -> bool:
            return False

        async for ev in self.runtime.stream_chat(
            session_id=session_id,
            prompt=str(job["prompt"]),
            history_rows=history,
            model_name=self.settings.model,
            system_prompt=None,
            max_steps=self.settings.max_steps,
            temperature=0.2,
            is_disconnected=_never_disconnected,
            unattended=True,
            owner_id=owner_id,
        ):
            if ev.event:
                emitted_events.append(ev.event)
            if (
                isinstance(ev.data, dict)
                and ev.data.get("session_id") == session_id
                and ev.data.get("task_run_id")
                and not task_run_id
            ):
                task_run_id = str(ev.data["task_run_id"])
            if (
                run_id_future is not None
                and not run_id_future.done()
                and ev.event == "status"
                and isinstance(ev.data, dict)
                and ev.data.get("task_run_id")
            ):
                run_id_future.set_result(str(ev.data["task_run_id"]))
            if ev.event == "approval_required" and isinstance(ev.data, dict):
                await self.notifications.notify_approval_required(
                    session_id=session_id,
                    job_name=str(job["name"]),
                    tool_name=str(ev.data.get("tool_name", "")),
                    owner_id=owner_id,
                    approval_id=str(ev.data.get("approval_id", "")),
                    task_run_id=task_run_id,
                    job_id=str(job.get("id", "")),
                    expires_at=str(ev.data.get("expires_at", "")),
                    risk_tier=int(ev.data.get("risk_tier", 1) or 1),
                    args=ev.data.get("args") if isinstance(ev.data.get("args"), dict) else {},
                )
            elif ev.event == "token" and isinstance(ev.data, dict):
                text_chunks.append(str(ev.data.get("delta", "")))
            elif ev.event == "done" and isinstance(ev.data, dict):
                final_status = str(ev.data.get("status", "completed"))
                if ev.data.get("task_run_id"):
                    task_run_id = str(ev.data["task_run_id"])

        if run_id_future is not None and not run_id_future.done():
            run_id_future.set_result(task_run_id)

        await self.db.mark_scheduled_job_run(str(job["id"]), status=final_status)
        await self.notifications.notify_job_digest(
            session_id=session_id,
            job_name=str(job["name"]),
            status=final_status,
            summary="".join(text_chunks),
            owner_id=owner_id,
            job_id=str(job.get("id", "")),
            task_run_id=task_run_id,
        )
        return emitted_events

    async def _watch_loop(self) -> None:
        """Auto-index new or modified workspace files via watchfiles."""
        existing = [str(d) for d in self.watch_dirs if d.exists()]
        if not existing:
            return
        async for changes in awatch(*existing, stop_event=self._stop_watch):
            for change_type, path_str in changes:
                if change_type in {Change.added, Change.modified}:
                    p = Path(path_str)
                    if (
                        await asyncio.to_thread(p.is_file)
                        and p.suffix.lower() in SUPPORTED_EXTENSIONS
                    ):
                        try:
                            await self.rag_store.ingest_path(str(p), background=True)
                        except Exception:
                            pass
