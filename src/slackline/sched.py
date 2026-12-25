"""Distributed job scheduler: a graph of jobs in the database, worked off by any number of processes on any machine.

Guarantees:
- A job runs when everything it needs has passed.
- A worker holds a lease and renews it. When the worker dies, the lease runs out and another worker takes the job over.
- All times come from the database, so workers do not have to agree on the time.
- Every completion carries the attempt number. A worker that lost its lease cannot overwrite the result of its successor.
- Results are stored under a hash of all inputs and tool versions, so unchanged work is never repeated.
"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import threading
import traceback
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from . import telemetry
from .store import Row, Store, now

StepFunction = Callable[[dict[str, Any], Callable[[str], str]], tuple[bool, dict[str, Any]]]


@dataclass
class Job:
    """One unit of work. `needs` names other jobs of the same run."""

    name: str
    step: str
    design: str
    payload: dict[str, Any]
    needs: list[str] = field(default_factory=list)
    priority: int = 0


def cache_key(step: str, payload: dict[str, Any], versions: str) -> str:
    text = json.dumps([step, payload, versions], sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()


class Scheduler:
    def __init__(self, store: Store, lease_seconds: float = 30.0) -> None:
        self.store, self.lease_seconds = store, lease_seconds

    def submit(self, name: str, jobs: list[Job], versions: Callable[[str], str], revision: str = "") -> str:
        """Adds a run. All of its jobs appear at once or not at all."""
        run_id = uuid.uuid4().hex[:12]
        names = {job.name for job in jobs}
        if len(names) != len(jobs):
            raise ValueError("job names must be unique inside a run")
        for job in jobs:
            if missing := set(job.needs) - names:
                raise ValueError(f"{job.name} needs unknown jobs: {', '.join(sorted(missing))}")
        _check_acyclic(jobs)
        created = self.store.time()
        with self.store.transaction():
            self.store.run("INSERT INTO runs (id, name, revision, created) VALUES (?, ?, ?, ?)", (run_id, name, revision, created))
            for i, job in enumerate(jobs):
                state = "waiting" if job.needs else "ready"
                self.store.run(
                    "INSERT INTO jobs (id, run_id, name, step, design, payload, cache_key, state, priority, created, ready)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (f"{run_id}/{job.name}", run_id, job.name, job.step, job.design, json.dumps(job.payload),
                     cache_key(job.step, job.payload, versions(job.step)), state, job.priority, created + i * 1e-6,
                     created if state == "ready" else None),
                )  # fmt: skip
                for need in job.needs:
                    self.store.run("INSERT INTO job_needs (job_id, needs) VALUES (?, ?)", (f"{run_id}/{job.name}", f"{run_id}/{need}"))
        return run_id

    def claim(self, worker: str) -> Row | None:
        """Takes the next ready job. Concurrent workers never get the same one and never wait for each other."""
        with self.store.transaction():
            rows = self.store.rows(
                f"UPDATE jobs SET state = 'running', worker = ?, attempt = attempt + 1, started = {self.store.clock},"
                f" lease_until = {self.store.clock} + ? WHERE id = ("
                "SELECT id FROM jobs WHERE state = 'ready' ORDER BY priority DESC, created, id LIMIT 1"
                + self.store.lock(" FOR UPDATE SKIP LOCKED")
                + ") RETURNING *",
                (worker, self.lease_seconds),
            )
        return rows[0] if rows else None

    def renew(self, job: Row) -> bool:
        """Extends the lease. False means that the job now belongs to somebody else."""
        changed = self.store.run(
            f"UPDATE jobs SET lease_until = {self.store.clock} + ? WHERE id = ? AND attempt = ? AND state = 'running'",
            (self.lease_seconds, job["id"], job["attempt"]),
        )
        return changed == 1

    def cached(self, job: Row) -> Row | None:
        return self.store.one("SELECT * FROM results WHERE cache_key = ?", (job["cache_key"],))

    def complete(self, job: Row, passed: bool, result: dict[str, Any], seconds: float = 0.0, cached: bool = False) -> bool:
        """Records a result and releases the jobs that were waiting for it."""
        text = json.dumps(result)
        with self.store.transaction():
            # Completions of one run take turns. Otherwise two last dependencies could each miss the other's commit.
            self.store.rows("SELECT id FROM runs WHERE id = ?" + self.store.lock(" FOR UPDATE"), (job["run_id"],))
            changed = self.store.run(
                f"UPDATE jobs SET state = ?, passed = ?, result = ?, finished = {self.store.clock}, cached = ?, lease_until = NULL"
                " WHERE id = ? AND attempt = ? AND state = 'running'",
                ("done" if passed else "failed", int(passed), text, int(cached), job["id"], job["attempt"]),
            )
            if not changed:
                return False
            if not cached:
                self.store.run(
                    f"INSERT INTO results (cache_key, step, passed, result, seconds, created) VALUES (?, ?, ?, ?, ?, {self.store.clock})"
                    " ON CONFLICT (cache_key) DO NOTHING",
                    (job["cache_key"], job["step"], int(passed), text, seconds),
                )
            self._release(job["id"], passed)
        return True

    def _release(self, job_id: str, passed: bool) -> None:
        if passed:
            self.store.run(
                f"UPDATE jobs SET state = 'ready', ready = {self.store.clock} WHERE state = 'waiting'"
                " AND id IN (SELECT job_id FROM job_needs WHERE needs = ?) AND NOT EXISTS ("
                "SELECT 1 FROM job_needs n JOIN jobs d ON d.id = n.needs WHERE n.job_id = jobs.id AND d.state <> 'done')",
                (job_id,),
            )
            return
        blocked = [job_id]
        while blocked:  # Everything downstream of a failure can never run.
            current = blocked.pop()
            for row in self.store.rows(
                f"UPDATE jobs SET state = 'skipped', finished = {self.store.clock} WHERE state = 'waiting'"
                " AND id IN (SELECT job_id FROM job_needs WHERE needs = ?) RETURNING id",
                (current,),
            ):
                blocked.append(row["id"])

    def fail_attempt(self, job: Row, error: str) -> None:
        """An infrastructure error, not a design failure: try again, and give up after the last attempt."""
        if job["attempt"] < job["max_attempts"]:
            self.store.run(
                "UPDATE jobs SET state = 'ready', worker = NULL, lease_until = NULL WHERE id = ? AND attempt = ? AND state = 'running'",
                (job["id"], job["attempt"]),
            )
        else:
            self.complete(job, False, {"error": error[-2000:]}, cached=True)  # Errors are never cached.

    def reap(self) -> int:
        """Returns jobs of dead workers to the queue."""
        expired = self.store.rows(f"SELECT * FROM jobs WHERE state = 'running' AND lease_until < {self.store.clock}")
        for job in expired:
            self.fail_attempt(job, "the worker disappeared")
        return len(expired)

    def pending(self, run_id: str | None = None) -> int:
        where, params = ("AND run_id = ?", (run_id,)) if run_id else ("", ())
        row = self.store.one(f"SELECT COUNT(*) AS n FROM jobs WHERE state IN ('waiting', 'ready', 'running') {where}", params)
        return int(row["n"]) if row else 0


def _check_acyclic(jobs: list[Job]) -> None:
    needs = {job.name: set(job.needs) for job in jobs}
    while needs:
        free = [name for name, open_ in needs.items() if not open_]
        if not free:
            raise ValueError(f"the jobs form a cycle: {', '.join(sorted(needs)[:5])}")
        for name in free:
            del needs[name]
        for open_ in needs.values():
            open_.difference_update(free)


class Worker:
    """Runs jobs in several threads until it is stopped or, with `drain`, until the queue is empty."""

    def __init__(self, scheduler: Scheduler, steps: dict[str, StepFunction], slots: int = 1, name: str | None = None) -> None:
        self.scheduler, self.steps, self.slots = scheduler, steps, slots
        self.name = name or f"{socket.gethostname()}-{os.getpid()}"
        self.stop = threading.Event()

    def run(self, drain: bool = False) -> None:
        threads = [threading.Thread(target=self._loop, args=(f"{self.name}/{i}", drain), daemon=True) for i in range(self.slots)]
        for thread in threads:
            thread.start()
        for thread in threads:
            while thread.is_alive():
                thread.join(0.5)  # Short waits keep the main thread open for signals.

    def _loop(self, name: str, drain: bool) -> None:
        idle = 0.02
        while not self.stop.is_set():
            job = self.scheduler.claim(name)
            if job:
                idle = 0.02
                self._execute(job)
                continue
            self.scheduler.reap()
            if drain and self.scheduler.pending() == 0:
                break
            self.stop.wait(idle)
            idle = min(idle * 1.5, 0.5)
        self.scheduler.store.close()

    def _execute(self, job: Row) -> None:
        hit = self.scheduler.cached(job)
        if hit:
            self.scheduler.complete(job, bool(hit["passed"]), json.loads(hit["result"]), cached=True)
            telemetry.job_finished(job["step"], "cached", 0.0)
            return
        finished = threading.Event()
        beat = threading.Thread(target=self._heartbeat, args=(job, finished), daemon=True)
        beat.start()
        started = now()
        try:
            with telemetry.span(f"step {job['step']}", design=job["design"], job=job["id"], attempt=job["attempt"]):
                passed, result = self.steps[job["step"]](json.loads(job["payload"]), self.scheduler.store.blob)
        except Exception:
            self.scheduler.fail_attempt(job, traceback.format_exc())
            telemetry.job_finished(job["step"], "error", now() - started)
            return
        finally:
            finished.set()
        self.scheduler.complete(job, passed, result, now() - started)
        telemetry.job_finished(job["step"], "passed" if passed else "failed", now() - started)

    def _heartbeat(self, job: Row, finished: threading.Event) -> None:
        while not finished.wait(self.scheduler.lease_seconds / 3):
            if not self.scheduler.renew(job):
                break
        self.scheduler.store.close()
