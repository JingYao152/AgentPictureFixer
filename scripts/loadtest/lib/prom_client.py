"""Lightweight Prometheus /metrics text exposition parser and snapshot diff helper."""

from __future__ import annotations

from dataclasses import dataclass, field
import math
import os
import re
from typing import Mapping
import urllib.parse
import urllib.request

_METRIC_LINE_RE = re.compile(
    r"^(?P<name>[a-zA-Z_:][a-zA-Z0-9_:]*)"
    r"(?:\{(?P<labels>[^}]*)\})?\s+"
    r"(?P<value>[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?|NaN|[+-]?Inf)"
    r"(?:\s+\d+)?$"
)
_LABEL_PAIR_RE = re.compile(r'([a-zA-Z_][a-zA-Z0-9_]*)="((?:\\.|[^"\\])*)"')


@dataclass(frozen=True)
class MetricSample:
    """Single parsed Prometheus metric sample."""

    name: str
    labels: tuple[tuple[str, str], ...]
    value: float

    def labels_dict(self) -> dict[str, str]:
        """Return sample labels as a plain dictionary."""
        return dict(self.labels)


@dataclass
class MetricsSnapshot:
    """Parsed Prometheus exposition snapshot supporting queries and diffs."""

    samples: list[MetricSample] = field(default_factory=list)

    def filter(
        self,
        name: str,
        labels: Mapping[str, str] | None = None,
    ) -> list[MetricSample]:
        """Return all samples matching metric ``name`` and optional label subset."""
        wanted = dict(labels or {})
        matched: list[MetricSample] = []
        for sample in self.samples:
            if sample.name != name:
                continue
            sample_labels = sample.labels_dict()
            if all(sample_labels.get(k) == v for k, v in wanted.items()):
                matched.append(sample)
        return matched

    def sum_value(
        self,
        name: str,
        labels: Mapping[str, str] | None = None,
    ) -> float:
        """Sum all sample values matching ``name`` and optional label subset."""
        return sum(sample.value for sample in self.filter(name, labels))

    def max_value(
        self,
        name: str,
        labels: Mapping[str, str] | None = None,
    ) -> float | None:
        """Return max sample value matching ``name`` and optional label subset."""
        matches = self.filter(name, labels)
        if not matches:
            return None
        return max(sample.value for sample in matches)

    def histogram_quantile(
        self,
        metric_base_name: str,
        quantile: float,
        labels: Mapping[str, str] | None = None,
    ) -> float | None:
        """Estimate a histogram quantile from ``<metric>_bucket`` cumulative counts."""
        bucket_samples = self.filter(f"{metric_base_name}_bucket", labels)
        if not bucket_samples:
            return None

        buckets: dict[float, float] = {}
        for sample in bucket_samples:
            le_raw = sample.labels_dict().get("le")
            if le_raw is None:
                continue
            bound = math.inf if le_raw == "+Inf" else float(le_raw)
            buckets[bound] = buckets.get(bound, 0.0) + sample.value

        if not buckets:
            return None

        ordered = sorted(buckets.items(), key=lambda item: item[0])
        total = ordered[-1][1]
        if total <= 0:
            return 0.0

        target_rank = max(0.0, min(1.0, quantile)) * total
        prev_bound = 0.0
        prev_count = 0.0
        for bound, count in ordered:
            if count >= target_rank:
                if math.isinf(bound):
                    return prev_bound
                bucket_delta = count - prev_count
                if bucket_delta <= 0:
                    return bound
                fraction = (target_rank - prev_count) / bucket_delta
                return prev_bound + fraction * (bound - prev_bound)
            prev_bound = bound
            prev_count = count
        return prev_bound


def parse_prometheus_text(payload: str) -> MetricsSnapshot:
    """Parse Prometheus text exposition format into a ``MetricsSnapshot``."""
    samples: list[MetricSample] = []
    for raw_line in payload.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        match = _METRIC_LINE_RE.match(line)
        if not match:
            continue
        name = match.group("name")
        labels_str = match.group("labels") or ""
        raw_val = match.group("value")
        try:
            value = float(raw_val)
        except ValueError:
            continue
        if math.isnan(value):
            continue
        parsed_labels: list[tuple[str, str]] = []
        if labels_str:
            for key, raw_label_val in _LABEL_PAIR_RE.findall(labels_str):
                unescaped = (
                    raw_label_val.replace(r"\"", '"')
                    .replace(r"\n", "\n")
                    .replace(r"\\", "\\")
                )
                parsed_labels.append((key, unescaped))
        parsed_labels.sort(key=lambda item: item[0])
        samples.append(MetricSample(name=name, labels=tuple(parsed_labels), value=value))
    return MetricsSnapshot(samples=samples)


def validate_http_url(url: str) -> str:
    """Validate that a target URL uses an explicit http or https scheme."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"Unsupported URL scheme or host: {url!r}")
    return url


def scrape_metrics(
    metrics_url: str = "http://api:8000/metrics",
    *,
    bearer_token: str | None = None,
    timeout_seconds: float = 5.0,
) -> MetricsSnapshot:
    """Scrape an internal Prometheus ``/metrics`` endpoint directly over HTTP."""
    validate_http_url(metrics_url)
    effective_token = (
        bearer_token if bearer_token is not None else os.getenv("METRICS_BEARER_TOKEN")
    )
    headers = {"Accept": "text/plain"}
    if effective_token:
        headers["Authorization"] = f"Bearer {effective_token}"
    req = urllib.request.Request(metrics_url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
        body = resp.read().decode("utf-8", errors="replace")
    return parse_prometheus_text(body)


def diff_snapshots(
    before: MetricsSnapshot,
    after: MetricsSnapshot,
) -> MetricsSnapshot:
    """Compute per-series delta ``after - before`` (clamped at 0 on counter reset)."""
    before_map: dict[tuple[str, tuple[tuple[str, str], ...]], float] = {
        (sample.name, sample.labels): sample.value for sample in before.samples
    }
    deltas: list[MetricSample] = []
    for sample in after.samples:
        key = (sample.name, sample.labels)
        prev = before_map.get(key, 0.0)
        delta = sample.value - prev
        if delta < 0:
            delta = sample.value
        deltas.append(MetricSample(name=sample.name, labels=sample.labels, value=delta))
    return MetricsSnapshot(samples=deltas)
