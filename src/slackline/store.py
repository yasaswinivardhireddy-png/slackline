"""Storage for runs, jobs, results and documents. SQLite serves one machine, PostgreSQL a cluster.

The SQL is the same for both. Placeholders are written as '?' and locking clauses are added only where PostgreSQL needs them.
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import threading
import time
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, revision TEXT, created DOUBLE PRECISION NOT NULL);
CREATE TABLE IF NOT EXISTS blobs (sha TEXT PRIMARY KEY, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs (id), name TEXT NOT NULL, step TEXT NOT NULL,
    design TEXT NOT NULL, payload TEXT NOT NULL, cache_key TEXT NOT NULL, state TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 0, attempt INTEGER NOT NULL DEFAULT 0, max_attempts INTEGER NOT NULL DEFAULT 3,
    worker TEXT, lease_until DOUBLE PRECISION, created DOUBLE PRECISION NOT NULL, ready DOUBLE PRECISION,
    started DOUBLE PRECISION, finished DOUBLE PRECISION, cached INTEGER NOT NULL DEFAULT 0, passed INTEGER, result TEXT);
CREATE INDEX IF NOT EXISTS jobs_queue ON jobs (state, priority DESC, created, id);
CREATE INDEX IF NOT EXISTS jobs_run ON jobs (run_id);
CREATE TABLE IF NOT EXISTS job_needs (job_id TEXT NOT NULL, needs TEXT NOT NULL, PRIMARY KEY (job_id, needs));
CREATE INDEX IF NOT EXISTS job_needs_reverse ON job_needs (needs);
CREATE TABLE IF NOT EXISTS results (
    cache_key TEXT PRIMARY KEY, step TEXT NOT NULL, passed INTEGER NOT NULL, result TEXT NOT NULL,
    seconds DOUBLE PRECISION NOT NULL, created DOUBLE PRECISION NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY, design TEXT NOT NULL, model TEXT NOT NULL, state TEXT NOT NULL, created DOUBLE PRECISION NOT NULL,
    finished DOUBLE PRECISION, root_cause TEXT, patch TEXT, steps TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY, source TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL, embedding {vector} NOT NULL);
"""

Row = dict[str, Any]


class Store:
    def __init__(self, url: str | None = None, dimensions: int = 384) -> None:
        self.url = url or os.environ.get("SLACKLINE_DB", "sqlite:///slackline.db")
        self.postgres = self.url.startswith("postgres")
        self.dimensions = dimensions
        self._local = threading.local()
        self._path = self.url.removeprefix("sqlite:///")
        if self._path == ":memory:":
            # A plain in-memory database belongs to one connection, and every thread has its own. This one is shared, and it
            # lives as long as the connection that is kept here.
            self._path = f"file:slackline-{uuid.uuid4().hex}?mode=memory&cache=shared"
            self._keep = sqlite3.connect(self._path, uri=True, check_same_thread=False)
        self._create()

    def _connect(self) -> Any:
        connection = getattr(self._local, "connection", None)
        if connection is None:
            if self.postgres:
                import psycopg
                from psycopg.rows import dict_row

                connect: Any = psycopg.connect
                connection = connect(self.url, autocommit=True, row_factory=dict_row)
            else:
                connection = sqlite3.connect(self._path, timeout=60, isolation_level=None, uri=self._path.startswith("file:"))
                connection.row_factory = lambda cursor, row: {c[0]: v for c, v in zip(cursor.description, row, strict=True)}
                connection.execute("PRAGMA journal_mode=WAL")
                connection.execute("PRAGMA synchronous=NORMAL")
            self._local.connection = connection
        return connection

    def _create(self) -> None:
        with self.transaction():
            if self.postgres:
                # Several workers may start at once, and concurrent CREATE statements would collide.
                self.run("SELECT pg_advisory_xact_lock(7301)")
                self.run("CREATE EXTENSION IF NOT EXISTS vector")
            vector = f"vector({self.dimensions})" if self.postgres else "BLOB"
            for statement in SCHEMA.replace("{vector}", vector).split(";"):
                if statement.strip():
                    self.run(statement)
            if self.postgres:
                self.run("CREATE INDEX IF NOT EXISTS documents_near ON documents USING hnsw (embedding vector_cosine_ops)")

    @contextmanager
    def transaction(self) -> Iterator[None]:
        connection = self._connect()
        connection.execute("BEGIN" if self.postgres else "BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            connection.execute("ROLLBACK")
            raise
        connection.execute("COMMIT")

    def run(self, sql: str, params: Sequence[Any] = ()) -> int:
        """Executes a statement and returns the number of changed rows."""
        cursor = self._connect().execute(self._sql(sql), tuple(params))
        return int(cursor.rowcount)

    def rows(self, sql: str, params: Sequence[Any] = ()) -> list[Row]:
        found: list[Row] = self._connect().execute(self._sql(sql), tuple(params)).fetchall()
        return found

    def one(self, sql: str, params: Sequence[Any] = ()) -> Row | None:
        found = self.rows(sql, params)
        return found[0] if found else None

    def _sql(self, sql: str) -> str:
        return sql.replace("%", "%%").replace("?", "%s") if self.postgres else sql

    @property
    def clock(self) -> str:
        """SQL for the current time of the database. Workers on several machines need one clock, or leases and the order of
        events would depend on how well their own clocks agree."""
        if self.postgres:
            return "EXTRACT(EPOCH FROM clock_timestamp())::double precision"
        return "((julianday('now') - 2440587.5) * 86400.0)"

    def time(self) -> float:
        row = self.one(f"SELECT {self.clock} AS t")
        assert row is not None
        return float(row["t"])

    def lock(self, clause: str) -> str:
        """Row locks for PostgreSQL. SQLite has a single writer, so BEGIN IMMEDIATE already excludes the others."""
        return clause if self.postgres else ""

    def put_blob(self, text: str) -> str:
        """Stores a text under its hash. Workers read sources from here, so they need no shared file system."""
        sha = hashlib.sha256(text.encode()).hexdigest()
        self.run("INSERT INTO blobs (sha, body) VALUES (?, ?) ON CONFLICT (sha) DO NOTHING", (sha, text))
        return sha

    def blob(self, sha: str) -> str:
        row = self.one("SELECT body FROM blobs WHERE sha = ?", (sha,))
        if row is None:
            raise KeyError(sha)
        return str(row["body"])

    def close(self) -> None:
        connection = getattr(self._local, "connection", None)
        if connection is not None:
            connection.close()
            self._local.connection = None


def now() -> float:
    return time.time()
