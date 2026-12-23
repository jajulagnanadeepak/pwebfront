"""A small, thread-safe metrics registry, written out in Prometheus' text format.

Request counters live in the API process. Numbers about deployments come from the database
at scrape time (app.services.monitoring), so they are the same whichever process answers.
"""

from __future__ import annotations

import threading
from collections import defaultdict
from collections.abc import Iterable, Sequence

# Seconds. Covers a cached read (a few ms) up to a slow GitHub call.
REQUEST_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)

Labels = tuple[tuple[str, str], ...]


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def format_labels(labels: Labels) -> str:
    if not labels:
        return ""
    return "{" + ",".join(f'{name}="{_escape(value)}"' for name, value in labels) + "}"


def format_number(value: float) -> str:
    if value == float("inf"):
        return "+Inf"
    return repr(float(value)) if not float(value).is_integer() else str(int(value))


class Counter:
    def __init__(self, name: str, help_text: str) -> None:
        self.name = name
        self.help = help_text
        self._values: dict[Labels, float] = defaultdict(float)
        self._lock = threading.Lock()

    def inc(self, labels: Labels = (), amount: float = 1.0) -> None:
        with self._lock:
            self._values[labels] += amount

    def render(self) -> Iterable[str]:
        yield f"# HELP {self.name} {self.help}"
        yield f"# TYPE {self.name} counter"
        with self._lock:
            items = sorted(self._values.items())
        for labels, value in items:
            yield f"{self.name}{format_labels(labels)} {format_number(value)}"


class Histogram:
    def __init__(self, name: str, help_text: str, buckets: Sequence[float]) -> None:
        self.name = name
        self.help = help_text
        self.buckets = tuple(sorted(buckets))
        self._counts: dict[Labels, list[int]] = {}
        self._sums: dict[Labels, float] = defaultdict(float)
        self._lock = threading.Lock()

    def observe(self, value: float, labels: Labels = ()) -> None:
        with self._lock:
            counts = self._counts.setdefault(labels, [0] * (len(self.buckets) + 1))
            for index, bound in enumerate(self.buckets):
                if value <= bound:
                    counts[index] += 1
            counts[-1] += 1
            self._sums[labels] += value

    def render(self) -> Iterable[str]:
        yield f"# HELP {self.name} {self.help}"
        yield f"# TYPE {self.name} histogram"
        with self._lock:
            items = sorted((labels, list(counts)) for labels, counts in self._counts.items())
            sums = dict(self._sums)
        for labels, counts in items:
            for bound, count in zip((*self.buckets, float("inf")), counts, strict=True):
                bucket = (*labels, ("le", format_number(bound)))
                yield f"{self.name}_bucket{format_labels(bucket)} {count}"
            yield f"{self.name}_sum{format_labels(labels)} {format_number(sums[labels])}"
            yield f"{self.name}_count{format_labels(labels)} {counts[-1]}"

    def snapshot(self) -> dict[Labels, tuple[int, float]]:
        """Count and total seconds per label set, for the monitoring page."""
        with self._lock:
            return {
                labels: (counts[-1], self._sums[labels]) for labels, counts in self._counts.items()
            }


def gauge(name: str, help_text: str, samples: Iterable[tuple[Labels, float]]) -> list[str]:
    lines = [f"# HELP {name} {help_text}", f"# TYPE {name} gauge"]
    lines += [f"{name}{format_labels(labels)} {format_number(value)}" for labels, value in samples]
    return lines


HTTP_REQUESTS = Counter("pweb_http_requests_total", "API requests answered, by route and status.")
HTTP_DURATION = Histogram(
    "pweb_http_request_duration_seconds",
    "Time to answer API requests, by route (streams count until their first byte).",
    REQUEST_BUCKETS,
)
RATE_LIMITED = Counter("pweb_rate_limited_total", "Requests refused by a rate limit, by limit.")
