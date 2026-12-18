import json
import logging
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from time import sleep
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from qa_agent.config import Settings
from qa_agent.domain.browser import BindingSpec
from qa_agent.domain.catalog import REVIEWERS
from qa_agent.execution.browser import BrowserJob, BrowserResult
from qa_agent.execution.storage import FILES, EvidenceStorage, SavedArtifact
from qa_agent.persistence.database import create_sessions
from qa_agent.persistence.execution_models import (
    Artifact,
    Attempt,
    Binding,
    Environment,
    EnvironmentRevision,
    Run,
    RunItem,
    RunJob,
    StepResult,
)
from qa_agent.persistence.knowledge_models import AnalysisJob
from qa_agent.persistence.models import Member, User, now
from qa_agent.workflows.graphs import browser_execution_flow

LEASE = timedelta(seconds=90)
RUNNER_TIMEOUT = 60
BROWSER_ENV = frozenset(
    {
        "SYSTEMROOT",
        "WINDIR",
        "PATH",
        "TEMP",
        "TMP",
        "TMPDIR",
        "LOCALAPPDATA",
        "USERPROFILE",
        "HOME",
        "XDG_CACHE_HOME",
        "PLAYWRIGHT_BROWSERS_PATH",
    }
)
log = logging.getLogger("qa_agent.worker")


@dataclass(frozen=True)
class Claim:
    job_id: UUID
    generation: int


@dataclass(frozen=True)
class Task:
    attempt_id: UUID
    job: BrowserJob


def launch(job: BrowserJob, directory: Path) -> BrowserResult:
    isolated_env = {
        name: value for name, value in os.environ.items() if name.upper() in BROWSER_ENV
    }
    browser_cache = isolated_env.get("PLAYWRIGHT_BROWSERS_PATH")
    if browser_cache and browser_cache != "0":
        isolated_env["PLAYWRIGHT_BROWSERS_PATH"] = str(Path(browser_cache).resolve())
    try:
        process = subprocess.run(
            [sys.executable, "-m", "qa_agent.execution.browser"],
            input=job.model_dump_json().encode(),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            cwd=directory,
            env=isolated_env,
            timeout=RUNNER_TIMEOUT,
            check=True,
        )
        return BrowserResult.model_validate_json(process.stdout)
    except subprocess.TimeoutExpired:
        return BrowserResult(
            status="incomplete",
            duration_ms=RUNNER_TIMEOUT * 1000,
            error_code="runner_deadline",
            detail="The browser exceeded its deadline. The last action could not be verified.",
        )
    except (OSError, subprocess.CalledProcessError, ValidationError):
        return BrowserResult(
            status="incomplete",
            duration_ms=0,
            error_code="runner_unavailable",
            detail="The isolated runner did not return an execution result.",
        )


class Worker:
    def __init__(self, settings: Settings, sessions=None, runner=launch):
        self.settings = settings
        self.sessions = sessions or create_sessions(settings.database_url.get_secret_value())
        self.storage = EvidenceStorage(settings.artifact_dir)
        self.runner = runner

    def _claim(self) -> Claim | None:
        with self.sessions.begin() as db:
            # Expired claims are fenced and finalized. A partial UI action cannot safely be replayed.
            expired = db.scalars(
                select(RunJob)
                .where(
                    RunJob.state == "running",
                    RunJob.lease_expires_at <= now(),
                )
                .order_by(RunJob.lease_expires_at)
                .limit(20)
                .with_for_update(skip_locked=True)
            ).all()
            for job in expired:
                run = db.get(Run, job.run_id)
                active = db.scalars(
                    select(Attempt)
                    .join(RunItem, RunItem.id == Attempt.run_item_id)
                    .where(
                        RunItem.run_id == run.id,
                        Attempt.status == "running",
                    )
                ).all()
                for attempt in active:
                    attempt.status, attempt.error_code = "incomplete", "worker_lease_expired"
                    attempt.finished_at = now()
                    attempt.duration_ms = max(
                        0, round((attempt.finished_at - attempt.created_at).total_seconds() * 1000)
                    )
                    attempt.detail = (
                        "The worker stopped reporting progress before an outcome was saved."
                    )
                self._finish(db, job, run, "interrupted")
            job = db.scalar(
                select(RunJob)
                .where(RunJob.state == "queued")
                .order_by(
                    RunJob.created_at,
                    RunJob.id,
                )
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if job is None:
                return None
            run = db.get(Run, job.run_id)
            job.state, job.lease_expires_at = "running", now() + LEASE
            job.lease_generation += 1
            run.state, run.started_at = "running", now()
            return Claim(job.id, job.lease_generation)

    @staticmethod
    def _current(db: Session, claim: Claim):
        return db.scalar(
            select(RunJob)
            .where(
                RunJob.id == claim.job_id,
                RunJob.lease_generation == claim.generation,
                RunJob.state == "running",
                RunJob.lease_expires_at > now(),
            )
            .with_for_update()
        )

    @staticmethod
    def _finish(db, job, run, state):
        job.state, job.lease_expires_at = "finished", None
        run.state, run.finished_at = state, now()
        db.add(
            AnalysisJob(
                project_id=run.project_id,
                resource_id=run.id,
                actor_id=run.requested_by,
                kind="post_run",
            )
        )
        log.info(json.dumps({"event": "run_finished", "run_id": str(run.id), "state": state}))

    def _take_next(self, claim: Claim) -> Task | None:
        with self.sessions.begin() as db:
            job = self._current(db, claim)
            if job is None:
                return None
            run = db.get(Run, job.run_id)
            remaining = db.scalars(
                select(RunItem)
                .where(
                    RunItem.run_id == run.id,
                    RunItem.disposition.is_(None),
                    ~select(Attempt.id).where(Attempt.run_item_id == RunItem.id).exists(),
                )
                .order_by(RunItem.created_at, RunItem.id)
            ).all()
            if run.cancellation_requested_at is not None:
                for item in remaining:
                    item.disposition, item.reason = "cancelled", "run_cancelled"
                self._finish(db, job, run, "cancelled")
                return None
            if not remaining:
                self._finish(db, job, run, "completed")
                return None
            revision = db.get(EnvironmentRevision, run.environment_revision_id)
            env = db.get(Environment, revision.environment_id)
            latest = db.scalar(
                select(EnvironmentRevision.id)
                .where(
                    EnvironmentRevision.environment_id == env.id,
                )
                .order_by(EnvironmentRevision.revision_number.desc())
                .limit(1)
            )
            role = db.scalar(
                select(Member.role)
                .join(User, User.id == Member.user_id)
                .where(
                    Member.project_id == run.project_id,
                    Member.user_id == run.requested_by,
                    User.disabled_at.is_(None),
                )
            )
            if role not in REVIEWERS:
                reason = "run_permission_revoked"
            elif (
                not env.enabled
                or latest != revision.id
                or revision.origin != self.settings.demo_origin
                or revision.target != "demo_cart"
            ):
                reason = "environment_changed"
            else:
                reason = None
            if reason is not None:
                for item in remaining:
                    item.disposition, item.reason = "skipped", reason
                self._finish(db, job, run, "interrupted")
                return None
            item = remaining[0]
            binding = db.get(Binding, item.binding_id)
            attempt = Attempt(project_id=run.project_id, run_item_id=item.id)
            db.add(attempt)
            job.lease_expires_at = now() + LEASE
            db.flush()
            return Task(
                attempt.id,
                BrowserJob(origin=revision.origin, spec=BindingSpec.model_validate(binding.spec)),
            )

    def _record(
        self, claim: Claim, task: Task, result: BrowserResult, files: list[SavedArtifact]
    ) -> bool:
        with self.sessions.begin() as db:
            job = self._current(db, claim)
            if job is None:
                return False
            attempt = db.get(Attempt, task.attempt_id)
            if attempt is None or attempt.status != "running":
                return False
            attempt.status, attempt.finished_at = result.status, now()
            attempt.duration_ms, attempt.detail = result.duration_ms, result.detail
            attempt.error_code, attempt.capture_errors = result.error_code, result.capture_errors
            for step in result.steps:
                db.add(
                    StepResult(
                        project_id=attempt.project_id, attempt_id=attempt.id, **step.model_dump()
                    )
                )
            for file in files:
                db.add(
                    Artifact(
                        project_id=attempt.project_id, attempt_id=attempt.id, **file.model_dump()
                    )
                )
            if result.status == "incomplete":
                self._finish(db, job, db.get(Run, job.run_id), "interrupted")
            else:
                job.lease_expires_at = now() + LEASE
            return True

    def work_once(self) -> bool:
        claim = self._claim()
        if claim is None:
            return False
        browser_execution_flow(lambda: self._run_claim(claim)).invoke({"run_id": str(claim.job_id)})
        return True

    def _run_claim(self, claim):
        self.storage.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        while task := self._take_next(claim):
            files = []
            persisted = False
            try:
                with tempfile.TemporaryDirectory(
                    prefix="browser-", dir=self.storage.root
                ) as folder:
                    directory = Path(folder)
                    result = self.runner(task.job, directory)
                    for kind, (filename, _, _) in FILES.items():
                        path = directory / filename
                        if not path.is_file() or path.is_symlink():
                            continue
                        try:
                            files.append(self.storage.store(kind, path))
                        except (OSError, ValueError):
                            result.capture_errors.append(f"{kind}_unavailable")
                    persisted = self._record(claim, task, result, files)
            finally:
                if not persisted:
                    for file in files:
                        self.storage.path(file.storage_key).unlink(missing_ok=True)
            if not persisted or result.status == "incomplete":
                break


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    worker = Worker(Settings())
    try:
        while True:
            if not worker.work_once():
                sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        worker.sessions.kw["bind"].dispose()


if __name__ == "__main__":
    main()
