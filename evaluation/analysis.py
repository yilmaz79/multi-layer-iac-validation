"""Decides which mutants the validator detected by comparing their JSON
summaries with the baseline runs, and builds the result tables."""

import csv
import json
import re
import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from evaluation.runner import BASELINE, RESULTS_FILE, STATUS_DONE, STATUS_NOT_APPLICABLE

FAILING = ("failed", "error")
ERROR_SEVERITY = "error"
RUNTIME_LAYER = "runtime"
LAYERS = ("static", "structural", "runtime")
# Parts of runtime messages that change between runs: pod name suffixes,
# hashes, container ages and durations
VOLATILE = (
    re.compile(r"-[a-z0-9]{8,10}-[a-z0-9]{5}\b"),
    re.compile(r"-[a-z0-9]{5}\b(?=[ :)])"),
    re.compile(r"\b[0-9a-f]{12,}\b"),
    re.compile(r"\b\d+(\.\d+)?\s*(ms|s|seconds?|minutes?|hours?)\b"),
    re.compile(r"\b(About )?an? (second|minute|hour)\b"),
)
DETECTED = "detected"
MISSED = "missed"
ERROR = "error"


def load_results(out_dir: Path) -> dict[str, list[dict[str, Any]]]:
    """Read the results of every target under the output directory."""
    results = {}
    for path in sorted(out_dir.glob(f"*/{RESULTS_FILE}")):
        lines = path.read_text(encoding="utf-8").splitlines()
        results[path.parent.name] = [json.loads(line) for line in lines if line.strip()]
    return results


def load_summary(path: str) -> dict[str, Any] | None:
    """Read a JSON summary of the validator."""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def finding_key(layer: str, finding: dict[str, Any]) -> tuple[str, str, str]:
    """Get the identity of a finding; volatile parts of runtime messages are
    masked."""
    message = str(finding.get("message", ""))
    if layer == RUNTIME_LAYER:
        for pattern in VOLATILE:
            message = pattern.sub("#", message)
    return (str(finding.get("rule_id", "")), str(finding.get("file", "")), message)


def error_findings(test: dict[str, Any]) -> set[tuple[str, str, str]]:
    """Get the keys of the error findings of a test."""
    return {
        finding_key(test.get("layer", ""), finding)
        for finding in test.get("findings") or []
        if finding.get("severity", ERROR_SEVERITY) == ERROR_SEVERITY
    }


@dataclass
class Baseline:
    """Outcomes and findings of the tests over the baseline runs."""

    outcomes: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    findings: dict[str, set[tuple[str, str, str]]] = field(
        default_factory=lambda: defaultdict(set)
    )
    durations: dict[str, list[float]] = field(default_factory=lambda: defaultdict(list))
    runs: int = 0

    def add(self, summary: dict[str, Any]) -> None:
        """Add the summary of a baseline run."""
        self.runs += 1
        for test in summary.get("tests") or []:
            self.outcomes[test["node_id"]].add(_outcome(test))
            self.findings[test["node_id"]] |= error_findings(test)
        for layer, data in (summary.get("layers") or {}).items():
            self.durations[layer].append(float(data.get("duration_in_sec", 0)))
        self.durations["total"].append(float(summary.get("duration_in_sec", 0)))

    def flaky(self) -> set[str]:
        """Get the tests whose outcome changed between baseline runs."""
        return {
            node_id for node_id, outcomes in self.outcomes.items() if len(outcomes) > 1
        }


def _outcome(test: dict[str, Any]) -> str:
    outcome = str(test.get("outcome", ""))
    return "failed" if outcome in FAILING else outcome


@dataclass(frozen=True)
class Detection:
    """Test of a mutant run that differs from the baseline."""

    node_id: str
    layer: str
    reason: str
    rules: tuple[str, ...] = ()


def detections(summary: dict[str, Any], baseline: Baseline) -> list[Detection]:
    """Get the tests of a mutant run that newly failed or report new error
    findings compared with the baseline; flaky tests are ignored."""
    flaky = baseline.flaky()
    found = []
    for test in summary.get("tests") or []:
        node_id, layer = test["node_id"], test.get("layer", "")
        if node_id in flaky or _outcome(test) != "failed":
            continue
        new = error_findings(test) - baseline.findings.get(node_id, set())
        rules = tuple(sorted({key[0] for key in new}))
        before = baseline.outcomes.get(node_id, set())
        if "failed" not in before:
            reason = "new test" if not before else "newly failed"
            found.append(Detection(node_id, layer, reason, rules))
        elif new:
            found.append(Detection(node_id, layer, "new finding", rules))
    return found


@dataclass
class MutantRow:  # pylint: disable=too-many-instance-attributes
    """Result of one mutant for the tables."""

    target: str
    mutant: str
    operator: str
    file_kind: str
    category: str
    description: str
    expected: str
    status: str
    file: str = ""
    change: str = ""
    layers: tuple[str, ...] = ()
    rules: tuple[str, ...] = ()
    tests: tuple[str, ...] = ()
    duration_in_sec: float = 0.0


def build_baseline(records: list[dict[str, Any]]) -> Baseline:
    """Collect the baseline runs of a target."""
    baseline = Baseline()
    for record in records:
        if record.get("kind") == BASELINE and record.get("status") == STATUS_DONE:
            summary = load_summary(record["summary"])
            if summary is not None:
                baseline.add(summary)
    return baseline


def mutant_row(target: str, record: dict[str, Any], baseline: Baseline) -> MutantRow:
    """Classify one mutant run."""
    mutation = record.get("mutation") or {}
    row = MutantRow(
        target=target,
        mutant=record["run_id"],
        operator=record.get("operator", ""),
        file_kind=record.get("file_kind", ""),
        category=record.get("category", ""),
        description=record.get("description", ""),
        expected=record.get("expected", ""),
        status=record.get("status", ""),
        file=mutation.get("file", ""),
        change=mutation.get("change", ""),
        duration_in_sec=float(record.get("duration_in_sec", 0)),
    )
    if row.status == STATUS_NOT_APPLICABLE:
        return row
    summary = (
        load_summary(record.get("summary", "")) if row.status == STATUS_DONE else None
    )
    if summary is None:
        row.status = ERROR
        return row
    found = detections(summary, baseline)
    row.status = DETECTED if found else MISSED
    row.layers = tuple(
        layer for layer in LAYERS if any(d.layer == layer for d in found)
    )
    row.rules = tuple(sorted({rule for d in found for rule in d.rules}))
    row.tests = tuple(d.node_id for d in found)
    return row


def analyze(out_dir: Path) -> tuple[list[MutantRow], dict[str, Baseline]]:
    """Classify the mutants of every target."""
    rows, baselines = [], {}
    for target, records in load_results(out_dir).items():
        baseline = build_baseline(records)
        baselines[target] = baseline
        rows += [
            mutant_row(target, record, baseline)
            for record in records
            if record.get("kind") == "mutant"
        ]
    return rows, baselines


def write_csv(rows: list[MutantRow], path: Path) -> None:
    """Write the mutant rows as CSV."""
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(
            [
                "target",
                "mutant",
                "category",
                "expected",
                "status",
                "layers",
                "rules",
                "file",
                "change",
                "duration_in_sec",
            ]
        )
        for row in rows:
            writer.writerow(
                [
                    row.target,
                    row.mutant,
                    row.category,
                    row.expected,
                    row.status,
                    " ".join(row.layers),
                    " ".join(row.rules),
                    row.file,
                    row.change,
                    row.duration_in_sec,
                ]
            )


def _table(header: list[str], rows: list[list[str]]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    return lines + ["| " + " | ".join(row) + " |" for row in rows]


def _rate(detected: int, total: int) -> str:
    return f"{detected}/{total} ({100 * detected / total:.0f}%)" if total else "–"


def _evaluated(rows: list[MutantRow]) -> list[MutantRow]:
    """Get the mutants that ran, without the control mutant."""
    return [
        row
        for row in rows
        if row.status in (DETECTED, MISSED) and row.category != "control"
    ]


def detection_table(rows: list[MutantRow]) -> list[str]:
    """Detection rate per target and defect category."""
    evaluated = _evaluated(rows)
    targets = sorted({row.target for row in evaluated})
    categories = sorted({row.category for row in evaluated})
    table = []
    for category in categories:
        cells = [category]
        for target in [*targets, None]:
            selected = [
                r
                for r in evaluated
                if r.category == category and target in (None, r.target)
            ]
            cells.append(
                _rate(sum(r.status == DETECTED for r in selected), len(selected))
            )
        table.append(cells)
    total = [
        _rate(
            sum(r.status == DETECTED for r in evaluated if t in (None, r.target)),
            sum(1 for r in evaluated if t in (None, r.target)),
        )
        for t in [*targets, None]
    ]
    return _table(["Category", *targets, "All"], [*table, ["All", *total]])


def layer_table(rows: list[MutantRow]) -> list[str]:
    """Mutants detected per layer, and by one layer only."""
    detected = [row for row in _evaluated(rows) if row.status == DETECTED]
    table = []
    for layer in LAYERS:
        by_layer = [row for row in detected if layer in row.layers]
        only = [row for row in by_layer if row.layers == (layer,)]
        table.append([layer, str(len(by_layer)), str(len(only))])
    return _table(["Layer", "Detected", "Detected only by this layer"], table)


def mutant_table(rows: list[MutantRow]) -> list[str]:
    """Expected and actual detection of every mutant."""
    table = [
        [
            row.target,
            row.mutant,
            row.expected,
            row.status,
            " ".join(row.layers) or "–",
            " ".join(row.rules) or "–",
        ]
        for row in rows
        if row.status != STATUS_NOT_APPLICABLE
    ]
    return _table(["Target", "Mutant", "Expected", "Result", "Layers", "Rules"], table)


def duration_table(baselines: dict[str, Baseline]) -> list[str]:
    """Mean and standard deviation of the baseline durations (s)."""
    columns = [*LAYERS, "total"]
    table = []
    for target, baseline in sorted(baselines.items()):
        cells = [target, str(baseline.runs)]
        for column in columns:
            values = baseline.durations.get(column) or []
            if not values:
                cells.append("–")
                continue
            spread = statistics.stdev(values) if len(values) > 1 else 0.0
            cells.append(f"{statistics.mean(values):.1f} ± {spread:.1f}")
        cells.append(str(len(baseline.flaky())))
        table.append(cells)
    return _table(
        ["Target", "Runs", *[f"{c} (s)" for c in columns], "Flaky tests"], table
    )


def write_markdown(
    rows: list[MutantRow], baselines: dict[str, Baseline], path: Path
) -> None:
    """Write the result tables as Markdown."""
    sections = [
        ("Detection rate by category", detection_table(rows)),
        ("Detection by layer", layer_table(rows)),
        ("Mutants", mutant_table(rows)),
        ("Baseline durations", duration_table(baselines)),
    ]
    lines = ["# Fault injection results", ""]
    for title, table in sections:
        lines += [f"## {title}", "", *table, ""]
    path.write_text("\n".join(lines), encoding="utf-8")
