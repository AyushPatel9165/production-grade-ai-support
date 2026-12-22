"""Structured logs and metrics (OBS-01, OBS-07, OBS-08, OBS-09).

Two controls, one small module, no external services:

**JSON logs with a fixed schema.** A log line that is a sentence is only readable by a human
who is already looking at it; a log line that is a JSON object with named fields can be
grepped, counted and alerted on. Every line carries `ts`, `level`, `event`, `request_id`
and whatever fields the call site adds. `request_id` travels in a context variable, so a
log written deep inside the retrieval pipeline still belongs to the request that caused it -
without threading the id through every signature.

**Counters in Prometheus text format.** `/metrics` exposes what an operator asks first:
how many requests, by route and status; how many abstentions, by reason; how long
retrieval and generation took; how many upstream failures. It is deliberately dependency
free (`prometheus_client` would be a fine choice in production, but a counter and a
formatter are twenty lines and cannot break an install).

The honest limit, also written in the docs: this is a *process-local* view. A multi-replica
deployment needs a scrape config or a real metrics backend; nothing here claims to aggregate.
"""

from __future__ import annotations

import json
import logging
import random
import sys
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Lock
from typing import Any

REQUEST_ID: ContextVar[str] = ContextVar("request_id", default="")

# Fields the formatter always emits, in this order, before any call-site extras.
_SCHEMA_FIELDS = ("ts", "level", "event", "logger", "request_id")


class JsonFormatter(logging.Formatter):
    """One JSON object per line, fixed core fields, call-site extras preserved."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created))
            + f".{int(record.msecs):03d}Z",
            "level": record.levelname,
            # `record.msg` is the event name here: call sites use logger.info("event", extra=...)
            "event": record.getMessage(),
            "logger": record.name,
            "request_id": REQUEST_ID.get(""),
        }
        for key, value in vars(record).items():
            if key in payload or key in _STD_ATTRS or key.startswith("_"):
                continue
            payload[key] = value
        if record.exc_info:
            payload["exc_type"] = getattr(record.exc_info[0], "__name__", "Exception")
        return json.dumps(payload, default=str, separators=(",", ":"))


_STD_ATTRS = {
    "args", "asctime", "created", "exc_info", "exc_text", "filename", "funcName", "levelname",
    "levelno", "lineno", "module", "msecs", "message", "msg", "name", "pathname", "process",
    "processName", "relativeCreated", "stack_info", "thread", "threadName", "taskName",
}  # fmt: skip


def configure_logging(level: str = "INFO", *, stream: Any | None = None) -> None:
    """Install the JSON formatter on the root logger, once.

    Only handlers *this function* installed are replaced. Wiping the root logger would
    silently break anything else that attached a handler - pytest's `caplog` is the first
    victim, and a log test that captures nothing passes for the wrong reason. That is not a
    hypothetical: it made `test_startup_logs_do_not_contain_credentials` vacuous until the
    test's own "expected logs" guard caught it.
    """
    root = logging.getLogger()
    for existing in list(root.handlers):
        if getattr(existing, "_structured", False):
            root.removeHandler(existing)
    handler = logging.StreamHandler(stream or sys.stdout)
    handler.setFormatter(JsonFormatter())
    handler._structured = True  # type: ignore[attr-defined]
    root.addHandler(handler)
    root.setLevel(getattr(logging, str(level).upper(), logging.INFO))


def render_labels(labels: tuple[tuple[str, str], ...]) -> str:
    """Prometheus label syntax, shared by `render()` and `snapshot()` so they cannot drift."""
    if not labels:
        return ""
    return "{" + ",".join(f'{k}="{v}"' for k, v in labels) + "}"


class Metrics:
    """Process-local counters and latency accumulators, rendered as Prometheus text."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._counters: dict[tuple[str, tuple[tuple[str, str], ...]], float] = {}
        self._latency: dict[tuple[str, tuple[tuple[str, str], ...]], tuple[int, float]] = {}

    def inc(self, name: str, labels: dict[str, str] | None = None, value: float = 1.0) -> None:
        key = (name, tuple(sorted((labels or {}).items())))
        with self._lock:
            self._counters[key] = self._counters.get(key, 0.0) + value

    def observe(self, name: str, milliseconds: float, labels: dict[str, str] | None = None) -> None:
        """Record a latency sample.

        Labels matter for OBS-08: "retrieval is slow" is not actionable, "the rerank stage is
        slow in hybrid mode" is. Same accumulator, one key per label set.
        """
        key = (name, tuple(sorted((labels or {}).items())))
        with self._lock:
            count, total = self._latency.get(key, (0, 0.0))
            self._latency[key] = (count + 1, total + milliseconds)

    def reset(self) -> None:
        with self._lock:
            self._counters.clear()
            self._latency.clear()

    def snapshot(self) -> dict[str, float]:
        """The same numbers as `render()`, as a dict, for the dashboard (OBS-06).

        Deliberately derived from one place: a dashboard that re-implements the metric names
        drifts from /metrics, and then two screens in the same system disagree.
        """
        values: dict[str, float] = {}
        with self._lock:
            counters = dict(self._counters)
            latency = dict(self._latency)
        for (name, labels), value in counters.items():
            label_text = ""
            if labels:
                label_text = "{" + ",".join(f'{k}="{v}"' for k, v in labels) + "}"
            values[f"{name}{label_text}"] = value
        for (name, labels), (count, total) in latency.items():
            suffix = render_labels(tuple(labels))
            values[f"{name}_count{suffix}"] = float(count)
            values[f"{name}_ms_sum{suffix}"] = round(total, 3)
            if count:
                values[f"{name}_ms_avg{suffix}"] = round(total / count, 3)
        return values

    def render(self) -> str:
        lines: list[str] = []
        with self._lock:
            counters = dict(self._counters)
            latency = dict(self._latency)
        for (name, labels), value in sorted(counters.items()):
            label_text = ""
            if labels:
                pairs = ",".join(f'{k}="{v}"' for k, v in labels)
                label_text = f"{{{pairs}}}"
            lines.append(f"{name}{label_text} {value:g}")
        for (name, labels), (count, total) in sorted(latency.items()):
            suffix = render_labels(labels)
            lines.append(f"{name}_count{suffix} {count}")
            lines.append(f"{name}_ms_sum{suffix} {round(total, 3)}")
            if count:
                lines.append(f"{name}_ms_avg{suffix} {round(total / count, 3)}")
        return "\n".join(lines) + "\n"


_SPAN_STACK: ContextVar[tuple[str, ...]] = ContextVar("span_stack", default=())
_span_logger = logging.getLogger("app.spans")


@contextmanager
def span(name: str, **attributes: object) -> Iterator[dict[str, object]]:
    """A timed span that lands in the log stream as one JSON line (OBS-03, AC-14).

    A trace backend is a deployment decision; a *trace* is not. Nesting is tracked in a
    context variable, so `chat -> retrieval -> rerank` comes out as three lines carrying the
    same `trace_id` and a parent pointer, and any log pipeline that can index JSON can
    reconstruct the tree. Durations also go to `/metrics` per span name.

    The yielded dict is mutable: call sites add fields once they know them (chunk counts,
    cache hits), and they are written on exit.
    """
    span_id = uuid.uuid4().hex[:12]
    parent = _SPAN_STACK.get()
    parent_id = parent[-1] if parent else ""
    trace_id = parent[0] if parent else span_id
    token = _SPAN_STACK.set((*parent, span_id))
    fields: dict[str, object] = {"trace_id": trace_id, **attributes}
    started = time.perf_counter()
    status = "ok"
    try:
        yield fields
    except Exception:
        status = "error"
        raise
    finally:
        _SPAN_STACK.reset(token)
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        METRICS.inc("span_total", {"span": name, "status": status})
        METRICS.observe("span_ms", duration_ms, {"span": name})
        _span_logger.info(
            "span",
            extra={
                "span": name,
                "span_id": span_id,
                "parent_id": parent_id,
                "duration_ms": duration_ms,
                "status": status,
                **fields,
            },
        )


class Sampler:
    """Log sampling that never samples the interesting failures (OBS-10).

    The rule from the PRD: every error and every abstention is retained, and only successful
    traffic is thinned. Sampling is the difference between an affordable log bill and no logs
    at all, but it is also how a rare 500 disappears from the evidence - so the decision is
    made per-record, by outcome, and never applied to metrics (counters are always exact).
    """

    #: statuses that are always logged, whatever the rate says
    ALWAYS = frozenset({400, 401, 403, 404, 408, 413, 422, 429, 500, 502, 503, 504})

    def __init__(self, rate: float = 1.0, seed: int | None = None) -> None:
        self.rate = min(max(float(rate), 0.0), 1.0)
        # Log sampling is a cost decision, not a security one - a CSPRNG would only
        # make the sampling non-reproducible in tests.
        self._rng = random.Random(seed)  # noqa: S311

    def should_log(self, status: int | None = None) -> bool:
        if status is not None and status >= 400:
            return True
        if self.rate >= 1.0:
            return True
        if self.rate <= 0.0:
            return False
        return self._rng.random() < self.rate

    def describe(self) -> dict[str, object]:
        return {"rate": self.rate, "always": sorted(self.ALWAYS)}


#: Process-wide sampler; `configure_logging` is not the owner of this policy, the app is.
LOG_SAMPLER = Sampler()

METRICS = Metrics()
