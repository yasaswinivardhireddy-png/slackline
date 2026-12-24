"""Metrics and traces. Both are optional: without the libraries every call does nothing."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

try:
    from prometheus_client import Counter, Histogram

    JOBS = Counter("slackline_jobs_total", "Finished jobs", ["step", "outcome"])
    SECONDS = Histogram("slackline_job_seconds", "Run time of a job", ["step"], buckets=(0.1, 0.3, 1, 3, 10, 30, 100, 300))
    TOKENS = Counter("slackline_model_tokens_total", "Tokens used by agents", ["model", "direction"])
    PATCHES = Counter("slackline_patches_total", "Patches proposed by agents", ["model", "outcome"])
except ImportError:  # pragma: no cover
    JOBS = SECONDS = TOKENS = PATCHES = None  # type: ignore[assignment]

try:
    from opentelemetry import trace

    _tracer: Any = trace.get_tracer("slackline")
except ImportError:  # pragma: no cover
    _tracer = None


@contextmanager
def span(name: str, **attributes: Any) -> Iterator[None]:
    """An OpenTelemetry span. It goes wherever the environment configures the exporter."""
    if _tracer is None:
        yield
        return
    with _tracer.start_as_current_span(name, attributes=attributes):
        yield


def job_finished(step: str, outcome: str, seconds: float) -> None:
    if JOBS is not None:
        JOBS.labels(step, outcome).inc()
        if outcome != "cached":
            SECONDS.labels(step).observe(seconds)


def model_used(model: str, prompt: int, completion: int) -> None:
    if TOKENS is not None:
        TOKENS.labels(model, "prompt").inc(prompt)
        TOKENS.labels(model, "completion").inc(completion)


def patch_checked(model: str, outcome: str) -> None:
    if PATCHES is not None:
        PATCHES.labels(model, outcome).inc()
