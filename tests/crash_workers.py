"""Kills workers while they run jobs and checks that nothing is lost, duplicated or changed.

    python -m tests.crash_workers --db postgresql://... --jobs 2000 --workers 6 --kills 30 --out results/scheduler.json

Every job hashes its number a few thousand times, so a wrong or mixed-up result would be visible.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import subprocess
import sys
import time
from pathlib import Path

from slackline.sched import Job, Scheduler, Worker
from slackline.store import Store

LEASE = 2.0


def work(payload, blob):
    value = str(payload["n"]).encode()
    for _ in range(20_000):
        value = hashlib.sha256(value).digest()
    time.sleep(0.01)
    return True, {"digest": value.hex()}


def expected(n: int) -> str:
    return work({"n": n}, None)[1]["digest"]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True)
    parser.add_argument("--jobs", type=int, default=2000)
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--kills", type=int, default=30)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--as-worker", action="store_true")
    args = parser.parse_args()
    store = Store(args.db)
    scheduler = Scheduler(store, LEASE)
    if args.as_worker:
        Worker(scheduler, {"work": work}, slots=2).run()
        return

    # Every tenth job waits for the nine before it, so that dependencies are tested as well.
    jobs = [Job(f"j{n}", "work", "x", {"n": n}, [f"j{k}" for k in range(n - 9, n)] if n % 10 == 9 else []) for n in range(args.jobs)]
    run_id = scheduler.submit("crash test", jobs, lambda step: str(time.time()))
    command = [sys.executable, "-m", "tests.crash_workers", "--db", args.db, "--as-worker"]
    workers = [subprocess.Popen(command) for _ in range(args.workers)]
    started, kills = time.time(), 0
    rng = random.Random(4)
    while scheduler.pending(run_id):
        time.sleep(0.25)
        if kills < args.kills:
            victim = rng.randrange(len(workers))
            workers[victim].kill()  # SIGKILL: no chance to clean up.
            workers[victim].wait()
            workers[victim] = subprocess.Popen(command)
            kills += 1
        if time.time() - started > 900:
            raise SystemExit("the run did not finish")
    seconds = time.time() - started
    for worker in workers:
        worker.kill()

    rows = store.rows("SELECT name, state, attempt, result, started, finished FROM jobs WHERE run_id = ?", (run_id,))
    by_name = {r["name"]: r for r in rows}
    wrong = [r["name"] for r in rows if r["state"] != "done" or json.loads(r["result"])["digest"] != expected(int(r["name"][1:]))]
    early = [
        name for name, r in by_name.items()
        if name.endswith("9") and any(by_name[f"j{k}"]["finished"] > r["started"] for k in range(int(name[1:]) - 9, int(name[1:])))
    ]  # fmt: skip
    report = {
        "jobs": args.jobs, "workers": args.workers, "killed_workers": kills, "taken_over": sum(r["attempt"] > 1 for r in rows),
        "lost_or_wrong": len(wrong), "started_too_early": len(early), "seconds": round(seconds, 1),
        "jobs_per_second": round(args.jobs / seconds, 1), "database": "postgresql" if store.postgres else "sqlite",
    }  # fmt: skip
    print(json.dumps(report, indent=1))
    if args.out:
        args.out.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    assert not wrong and not early and len(rows) == args.jobs, (wrong[:5], early[:5])


if __name__ == "__main__":
    main()
