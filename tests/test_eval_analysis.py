import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from evaluation import analysis
from evaluation.__main__ import EXIT_FAILURE, EXIT_SUCCESS, main, parse_args
from evaluation.analysis import Baseline

K8_02 = "test_structural.py::test_rule[K8-02]"
DF_03 = "test_structural.py::test_rule[DF-03]"
RK_01 = "test_runtime_k8s.py::test_workloads_ready"
FLAKY = "test_runtime_k8s.py::test_service_endpoints"


def _finding(rule, message, severity="error"):
    return {"rule_id": rule, "file": "f", "message": message, "severity": severity}


def _test(node_id, outcome, layer="structural", findings=None):
    return {
        "node_id": node_id,
        "layer": layer,
        "outcome": outcome,
        "findings": findings or [],
    }


def _summary(tests, duration=10.0):
    return {
        "duration_in_sec": duration,
        "layers": {"structural": {"duration_in_sec": 1.0}},
        "tests": tests,
    }


BASELINE_TESTS = [
    _test(K8_02, "passed"),
    _test(DF_03, "failed", findings=[_finding("DF-03", "root user in a")]),
    _test(
        RK_01,
        "failed",
        "runtime",
        [_finding("RK-01", "web-6d5f8c7b9d-x2x9z not ready after 12 s")],
    ),
]


def _baseline():
    baseline = Baseline()
    baseline.add(_summary([*BASELINE_TESTS, _test(FLAKY, "passed", "runtime")], 10))
    baseline.add(_summary([*BASELINE_TESTS, _test(FLAKY, "failed", "runtime")], 12))
    return baseline


@pytest.mark.parametrize(
    "message",
    [
        "web-7c9b8d6f5c-abcde not ready after 30 s",
        "web-6d5f8c7b9d-x2x9z not ready after 2 minutes",
    ],
)
def test_finding_key_success_when_runtime_message_volatile(message):
    first = analysis.finding_key("runtime", _finding("RK-01", message))
    second = analysis.finding_key(
        "runtime", _finding("RK-01", "web-6d5f8c7b9d-x2x9z not ready after 12 s")
    )

    assert first == second


def test_finding_key_success_when_structural_message_kept():
    assert analysis.finding_key("structural", _finding("K8-02", "port 80"))[2] == (
        "port 80"
    )


def test_error_findings_success():
    test = _test(
        DF_03,
        "failed",
        findings=[_finding("DF-03", "a"), _finding("DF-04", "b", "warning")],
    )

    assert analysis.error_findings(test) == {("DF-03", "f", "a")}


def test_baseline_success():
    baseline = _baseline()

    assert baseline.runs == 2
    assert baseline.flaky() == {FLAKY}
    assert baseline.durations["total"] == [10, 12]


def test_detections_success():
    summary = _summary(
        [
            _test(K8_02, "failed", findings=[_finding("K8-02", "targetPort 1080")]),
            _test(
                DF_03,
                "failed",
                findings=[
                    _finding("DF-03", "root user in a"),
                    _finding("DF-03", "root user in b"),
                ],
            ),
            _test(
                RK_01,
                "error",
                "runtime",
                [_finding("RK-01", "web-7c9b8d6f5c-abcde not ready after 30 s")],
            ),
            _test(FLAKY, "failed", "runtime"),
            _test("test_static.py::test_new", "failed", "static"),
            _test("test_static.py::test_skip", "skipped", "static"),
        ]
    )

    found = analysis.detections(summary, _baseline())

    assert [(d.node_id, d.reason, d.rules) for d in found] == [
        (K8_02, "newly failed", ("K8-02",)),
        (DF_03, "new finding", ("DF-03",)),
        ("test_static.py::test_new", "new test", ()),
    ]


def _write_results(tmp_path, records, summaries):
    target_dir = tmp_path / "sample"
    target_dir.mkdir(parents=True)
    for name, summary in summaries.items():
        (target_dir / f"{name}.json").write_text(json.dumps(summary))
    lines = []
    for record in records:
        if record.get("summary"):
            record = {
                **record,
                "summary": str(target_dir / f"{record['summary']}.json"),
            }
        lines.append(json.dumps(record))
    (target_dir / "results.jsonl").write_text("\n".join(lines) + "\n")


RECORDS = [
    {"run_id": "baseline-1", "kind": "baseline", "status": "done", "summary": "b1"},
    {
        "run_id": "baseline-2",
        "kind": "baseline",
        "status": "done",
        "summary": "missing",
    },
    {
        "run_id": "M00-yaml",
        "kind": "mutant",
        "operator": "M00",
        "category": "control",
        "status": "done",
        "summary": "m0",
        "expected": "not detected",
    },
    {
        "run_id": "M01-kubernetes",
        "kind": "mutant",
        "operator": "M01",
        "category": "configuration data",
        "status": "done",
        "summary": "m1",
        "mutation": {"file": "k8s/db.yaml", "site": "Service/db", "change": "x"},
        "duration_in_sec": 12.5,
    },
    {
        "run_id": "M16-kubernetes",
        "kind": "mutant",
        "operator": "M16",
        "category": "security",
        "status": "done",
        "summary": "m16",
    },
    {
        "run_id": "M12-compose",
        "kind": "mutant",
        "operator": "M12",
        "category": "service",
        "status": "not_applicable",
    },
    {
        "run_id": "M19-dockerfile",
        "kind": "mutant",
        "operator": "M19",
        "category": "syntax",
        "status": "error",
    },
]
SUMMARIES = {
    "b1": _summary(BASELINE_TESTS),
    "m0": _summary(BASELINE_TESTS),
    "m1": _summary(
        [
            _test(K8_02, "failed", findings=[_finding("K8-02", "p")]),
            _test(RK_01, "failed", "runtime", [_finding("RK-01", "db not ready")]),
        ]
    ),
    "m16": _summary(BASELINE_TESTS),
}


def test_analyze_success(tmp_path):
    _write_results(tmp_path, RECORDS, SUMMARIES)

    rows, baselines = analysis.analyze(tmp_path)

    assert baselines["sample"].runs == 1
    assert [(row.mutant, row.status) for row in rows] == [
        ("M00-yaml", "missed"),
        ("M01-kubernetes", "detected"),
        ("M16-kubernetes", "missed"),
        ("M12-compose", "not_applicable"),
        ("M19-dockerfile", "error"),
    ]
    assert rows[1].layers == ("structural", "runtime")
    assert rows[1].rules == ("K8-02", "RK-01")
    assert rows[1].file == "k8s/db.yaml"


def test_tables_success(tmp_path):
    _write_results(tmp_path, RECORDS, SUMMARIES)
    rows, baselines = analysis.analyze(tmp_path)

    analysis.write_csv(rows, tmp_path / "mutants.csv")
    analysis.write_markdown(rows, baselines, tmp_path / "results.md")

    markdown = (tmp_path / "results.md").read_text(encoding="utf-8")
    assert "| configuration data | 1/1 (100%) | 1/1 (100%) |" in markdown
    assert "| security | 0/1 (0%) | 0/1 (0%) |" in markdown
    assert "| All | 1/2 (50%) | 1/2 (50%) |" in markdown
    assert "| runtime | 1 | 0 |" in markdown
    assert "M12-compose" not in markdown
    assert "| sample | 1 | – | 1.0 ± 0.0 | – | 10.0 ± 0.0 | 0 |" in markdown
    assert (tmp_path / "mutants.csv").read_text(encoding="utf-8").count("\n") == 6


def test_rate_success():
    assert analysis._rate(0, 0) == "–"


def test_load_summary_fail_when_invalid(tmp_path):
    (tmp_path / "bad.json").write_text("{")

    assert analysis.load_summary(str(tmp_path / "bad.json")) is None


def test_parse_args_success():
    args = parse_args(
        ["run", "--target", "targets/sample.yaml", "--operators", "M01,M02"]
    )

    assert args.command == "run"
    assert args.baseline_runs == 3
    assert args.operators == "M01,M02"


@patch("evaluation.__main__.Evaluation")
@patch("evaluation.__main__.load_target_config")
def test_main_run_success(mock_load, mock_evaluation, tmp_path):
    mock_load.return_value = (SimpleNamespace(name="sample"), True)
    mock_evaluation.return_value.run.return_value = True

    exit_code = main(
        [
            "--out-dir",
            str(tmp_path),
            "run",
            "--target",
            "t.yaml",
            "--operators",
            "M01, M02",
        ]
    )

    assert exit_code == EXIT_SUCCESS
    assert mock_evaluation.call_args.args[3] is None
    operators, runs = mock_evaluation.return_value.run.call_args.args
    assert [op.code for op in operators] == ["M01", "M02"]
    assert runs == 3


@pytest.mark.parametrize(
    "loaded, ran", [((None, False), True), ((object(), True), False)]
)
@patch("evaluation.__main__.Evaluation")
@patch("evaluation.__main__.load_target_config")
def test_main_run_fail(mock_load, mock_evaluation, loaded, ran):
    mock_load.return_value = loaded
    mock_evaluation.return_value.run.return_value = ran

    assert main(["run", "--target", "t.yaml"]) == EXIT_FAILURE


def test_main_summarize_success(tmp_path):
    _write_results(tmp_path, RECORDS, SUMMARIES)

    assert main(["--out-dir", str(tmp_path), "summarize"]) == EXIT_SUCCESS
    assert (tmp_path / "results.md").is_file()


def test_main_summarize_fail_when_no_results(tmp_path):
    assert main(["--out-dir", str(tmp_path), "summarize"]) == EXIT_FAILURE
