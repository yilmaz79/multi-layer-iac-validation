import json
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from iac_validator import report
from iac_validator.report import CaseResult, SummaryCollector

NODE_ID = "test_structural.py::test_rule[DF-01]"
FINDING = {
    "rule_id": "DF-01",
    "severity": "error",
    "file": "vote/Dockerfile",
    "message": "The base image is not pinned.",
    "line": 1,
}


def make_report(
    when="call",
    outcome="passed",
    longrepr=None,
    duration=1.0,
    keywords=None,
    user_properties=None,
    nodeid=NODE_ID,
):
    return pytest.TestReport(
        nodeid=nodeid,
        location=("test_structural.py", 1, "test_rule"),
        keywords=keywords if keywords is not None else {"structural": 1},
        outcome=outcome,
        longrepr=longrepr,
        when=when,
        duration=duration,
        user_properties=user_properties or [],
    )


def feed(collector, *reports):
    for phase_report in reports:
        collector.pytest_runtest_logreport(phase_report)


@pytest.fixture(name="collector")
def fixture_collector():
    return SummaryCollector("targets/test-project.yaml", ["static", "structural"])


@pytest.mark.parametrize(
    "keywords, expected",
    [({"runtime": 1}, "runtime"), ({"static": 1, "x": 1}, "static"), ({}, "unknown")],
)
def test_get_layer_success(keywords, expected):
    assert report.get_layer(make_report(keywords=keywords)) == expected


def test_get_message_success():
    crash = Mock()
    crash.reprcrash.message = "AssertionError: boom"

    assert report.get_message(make_report()) == ""
    assert report.get_message(make_report(longrepr=("f.py", 3, "Skipped: x"))) == (
        "Skipped: x"
    )
    assert report.get_message(make_report(longrepr=crash)) == "AssertionError: boom"
    assert report.get_message(make_report(longrepr="plain")) == "plain"


def test_get_findings_success():
    properties = [("category", "security"), ("findings", json.dumps([FINDING]))]

    assert report.get_findings(make_report(user_properties=properties)) == [FINDING]
    assert not report.get_findings(make_report())


@pytest.mark.parametrize(
    "when, outcome, expected",
    [
        ("call", "passed", "passed"),
        ("call", "failed", "failed"),
        ("setup", "failed", "error"),
        ("teardown", "failed", "error"),
        ("setup", "skipped", "skipped"),
    ],
)
def test_get_phase_outcome_success(when, outcome, expected):
    assert report.get_phase_outcome(make_report(when=when, outcome=outcome)) == (
        expected
    )


def test_collector_success_when_test_passes(collector):
    feed(
        collector,
        make_report(when="setup", duration=0.5),
        make_report(when="call", duration=1.0),
        make_report(when="teardown", duration=0.25),
    )

    assert collector.results[NODE_ID] == CaseResult(
        node_id=NODE_ID, layer="structural", duration_in_sec=1.75
    )


def test_collector_success_when_test_fails_with_findings(collector):
    properties = [("findings", json.dumps([FINDING]))]
    feed(
        collector,
        make_report(when="setup"),
        make_report(
            when="call",
            outcome="failed",
            longrepr="[DF-01] error",
            user_properties=properties,
        ),
        make_report(
            when="teardown",
            outcome="failed",
            longrepr="cleanup failed",
            user_properties=properties,
        ),
    )

    result = collector.results[NODE_ID]
    assert result.outcome == "failed"
    assert result.message == "[DF-01] error"
    assert result.findings == [FINDING]


def test_collector_success_when_setup_errors(collector):
    feed(
        collector,
        make_report(when="setup", outcome="failed", longrepr="Starting failed."),
        make_report(when="teardown"),
    )

    assert collector.results[NODE_ID].outcome == "error"
    assert collector.results[NODE_ID].message == "Starting failed."


def test_build_success(collector):
    feed(
        collector,
        make_report(nodeid="a", keywords={"static": 1}, duration=2.0),
        make_report(nodeid="b", outcome="failed", longrepr="x", duration=1.0),
        make_report(
            nodeid="c", when="setup", outcome="skipped", longrepr=("f", 1, "s")
        ),
        make_report(nodeid="d", keywords={"runtime": 1}, duration=3.0),
    )

    summary = collector.build(exit_code=1)

    assert summary["version"] == report.SUMMARY_VERSION
    assert summary["target"] == "targets/test-project.yaml"
    assert summary["exit_code"] == 1
    assert summary["passed"] is False
    assert summary["totals"] == {"passed": 2, "failed": 1, "error": 0, "skipped": 1}
    assert summary["layers"]["static"] == {
        "passed": 1,
        "failed": 0,
        "error": 0,
        "skipped": 0,
        "duration_in_sec": 2.0,
    }
    assert summary["layers"]["structural"]["failed"] == 1
    assert summary["layers"]["structural"]["skipped"] == 1
    # A layer that was not selected still shows up when a test is marked with it
    assert summary["layers"]["runtime"]["passed"] == 1
    assert [test["node_id"] for test in summary["tests"]] == ["a", "b", "c", "d"]
    assert summary["duration_in_sec"] >= 0


def test_build_success_when_no_tests(collector):
    summary = collector.build(exit_code=0)

    assert summary["passed"] is True
    assert summary["totals"] == dict.fromkeys(report.OUTCOMES, 0)
    assert set(summary["layers"]) == {"static", "structural"}
    assert not summary["tests"]


def test_write_success(collector, tmp_path):
    feed(collector, make_report())
    path = tmp_path / "reports" / "summary.json"

    success = collector.write(path, exit_code=0)

    assert success is True
    written = json.loads(path.read_text(encoding="utf-8"))
    assert written["tests"][0]["node_id"] == NODE_ID


def test_write_fail_when_writing_fails(collector, tmp_path):
    with patch.object(Path, "write_text", side_effect=OSError("disk full")):
        success = collector.write(tmp_path / "summary.json", exit_code=0)

    assert success is False


def test_get_summary_path_success():
    moment = datetime(2026, 12, 13, 23, 5, 9, tzinfo=timezone(timedelta(hours=3)))

    path = report.get_summary_path(Path("reports"), "voting-app", moment)

    assert path == Path("reports/voting-app-20261213T200509Z.json")
    assert moment.astimezone(UTC).hour == 20
