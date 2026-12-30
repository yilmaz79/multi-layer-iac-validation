"""JSON summary of a validation run: duration and test counts per layer and
the result and findings of every test."""

import json
import time
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from loguru import logger

from iac_validator.config import Layer

SUMMARY_VERSION = 1
UNKNOWN_LAYER = "unknown"
OUTCOMES = ("passed", "failed", "error", "skipped")


@dataclass
class CaseResult:
    """Result of one test, merged from its setup, call and teardown phases."""

    node_id: str
    layer: str
    outcome: str = "passed"
    duration_in_sec: float = 0.0
    message: str = ""
    findings: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class LayerSummary:
    """Test counts and summed test durations of one layer."""

    passed: int = 0
    failed: int = 0
    error: int = 0
    skipped: int = 0
    duration_in_sec: float = 0.0


def get_layer(report: pytest.TestReport) -> str:
    """Get the validation layer from the markers of the test."""
    return next(
        (str(layer) for layer in Layer if str(layer) in report.keywords), UNKNOWN_LAYER
    )


def get_message(report: pytest.TestReport) -> str:
    """Get the short failure or skip reason of a test phase."""
    longrepr = report.longrepr
    if longrepr is None:
        return ""
    if isinstance(longrepr, tuple):
        return str(longrepr[2])
    crash = getattr(longrepr, "reprcrash", None)
    if crash is not None:
        return str(crash.message)
    return str(longrepr)


def get_findings(report: pytest.TestReport) -> list[dict[str, Any]]:
    """Get the findings the test recorded with record_property."""
    findings: list[dict[str, Any]] = []
    for name, value in report.user_properties:
        if name == "findings":
            findings += json.loads(str(value))
    return findings


def get_phase_outcome(report: pytest.TestReport) -> str:
    """Get the outcome of a test phase the way JUnit XML counts it: a failed
    setup or teardown is an error, a failed call is a failure."""
    if report.skipped:
        return "skipped"
    if report.failed:
        return "failed" if report.when == "call" else "error"
    return "passed"


class SummaryCollector:
    """pytest plugin that collects the results of a validation run and writes
    them as a JSON summary."""

    def __init__(self, target: str, layers: list[str]) -> None:
        self.target = target
        self.layers = layers
        self.started_at = datetime.now(UTC)
        self.started = time.perf_counter()
        self.results: dict[str, CaseResult] = {}

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        """Merge a test phase report into the result of the test."""
        result = self.results.setdefault(
            report.nodeid, CaseResult(node_id=report.nodeid, layer=get_layer(report))
        )
        result.duration_in_sec += report.duration
        # user_properties is the same list in every phase: the last phase holds all findings
        result.findings = get_findings(report)
        outcome = get_phase_outcome(report)
        # The first non-passed phase decides; a teardown error after a failure is kept as failure
        if outcome != "passed" and result.outcome == "passed":
            result.outcome = outcome
            result.message = get_message(report)

    def summarize(self) -> dict[str, LayerSummary]:
        """Count the test outcomes and sum the durations per layer."""
        layers = {layer: LayerSummary() for layer in self.layers}
        for result in self.results.values():
            summary = layers.setdefault(result.layer, LayerSummary())
            setattr(summary, result.outcome, getattr(summary, result.outcome) + 1)
            summary.duration_in_sec += result.duration_in_sec
        return layers

    def build(self, exit_code: int) -> dict[str, Any]:
        """Build the JSON document of the summary."""
        layers = self.summarize()
        totals = {
            outcome: sum(getattr(layer, outcome) for layer in layers.values())
            for outcome in OUTCOMES
        }
        return {
            "version": SUMMARY_VERSION,
            "target": self.target,
            "started_at": self.started_at.isoformat(timespec="seconds"),
            "duration_in_sec": round(time.perf_counter() - self.started, 3),
            "exit_code": exit_code,
            "passed": exit_code == 0,
            "totals": totals,
            "layers": {
                name: {
                    **asdict(layer),
                    "duration_in_sec": round(layer.duration_in_sec, 3),
                }
                for name, layer in layers.items()
            },
            "tests": [
                {**asdict(result), "duration_in_sec": round(result.duration_in_sec, 3)}
                for result in self.results.values()
            ],
        }

    def write(self, path: Path, exit_code: int) -> bool:
        """Write the JSON summary to the given path."""
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps(self.build(exit_code), indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
        except OSError as error:
            logger.error(f"Writing the JSON summary {path} failed. Cause: {error}")
            return False
        logger.info(f"Wrote the JSON summary {path}.")
        return True


def get_summary_path(report_dir: Path, target_name: str, moment: datetime) -> Path:
    """Get the path of the JSON summary of a run: <target>-<UTC time>.json."""
    stamp = moment.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    return report_dir / f"{target_name}-{stamp}.json"
