"""SQLite-backed APScheduler and watchfiles folder auto-indexer."""

from __future__ import annotations

import asyncio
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
    ) -> None:
        self.settings = settings
        self.db = db
        self.runtime = runtime
        self.rag_store = rag_store
        self.watch_dirs = [Path(d).resolve() for d in (watch_dirs or [])]
        self._scheduler = AsyncIOScheduler()
        self._watch_task: asyncio.Task[None] | None = None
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
        """Stop APScheduler and watchfiles background task cleanly."""
        self._stop_watch.set()
        if self._watch_task is not None and not self._watch_task.done():
            self._watch_task.cancel()
            try:
                await self._watch_task
            except asyncio.CancelledError:
                pass
        if self._scheduler.running:
            self._scheduler.shutdown(wait=False)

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
    ) -> dict[str, Any]:
        """Persist a scheduled job (enforcing max_tier_auto=0) and schedule it."""
        CronTrigger.from_crontab(cron_expr)
        job = await self.db.create_scheduled_job(
            name=name,
            cron_expr=cron_expr,
            prompt=prompt,
            session_id=session_id,
            max_tier_auto=0,
        )
        if self._scheduler.running:
            self._register_cron_job(job)
        return job

    async def run_job_by_id(self, job: dict[str, Any]) -> list[str]:
        """Execute a scheduled job with unattended=True (Tier 1/2 pause & alert mobile)."""
        session_id = job.get("session_id")
        if not session_id:
            sess = await self.db.create_session(
                title=f"Scheduled: {job['name']}",
                active_model=self.settings.model,
            )
            session_id = str(sess["id"])

        await self.db.add_message(session_id, "user", str(job["prompt"]))
        history = await self.db.list_messages(session_id)

        emitted_events: list[str] = []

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
        ):
            if ev.event:
                emitted_events.append(ev.event)

        await self.db.mark_scheduled_job_run(str(job["id"]))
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
