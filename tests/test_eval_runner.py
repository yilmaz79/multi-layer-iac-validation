import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

from evaluation import runner
from evaluation.catalog import get_operators
from evaluation.operators import FileKind, Mutation
from tests.eval_fixtures import TARGET, make_repo

RUNNER_SUBPROCESS_RUN = "evaluation.runner.subprocess.run"
RUNNER_PREPARE_REPOSITORY = "evaluation.runner.prepare_repository"
RUNNER_RUN_TOOL = "evaluation.runner.run_tool"


@pytest.fixture(name="sample")
def fixture_sample(tmp_path):
    return make_repo(tmp_path)


def test_remove_tree_success_when_read_only(tmp_path):
    directory = tmp_path / "tree"
    directory.mkdir()
    read_only = directory / "object"
    read_only.write_text("x")
    os.chmod(read_only, stat.S_IREAD)

    runner.remove_tree(directory)
    runner.remove_tree(directory)

    assert not directory.exists()


def test_copy_repository_success(sample, tmp_path):
    destination = tmp_path / "copy"
    destination.mkdir()
    (destination / "stale").write_text("x")

    runner.copy_repository(sample[1], destination)

    assert (destination / "app" / "Dockerfile").is_file()
    assert not (destination / "stale").exists()


def test_available_envs_success(sample, tmp_path):
    config, _ = make_repo(tmp_path / "plain", {"name": "plain", "dockerfiles": []})

    assert runner.available_envs(sample[0]) == ["compose", "kubernetes"]
    assert not runner.available_envs(config)


@pytest.mark.parametrize(
    "kind, file, expected",
    [
        (FileKind.COMPOSE, "docker-compose.yml", ["compose"]),
        (FileKind.KUBERNETES, "k8s/db.yaml", ["kubernetes"]),
        (FileKind.YAML, "k8s/db.yaml", ["compose", "kubernetes"]),
        (FileKind.DOCKERFILE, "app/Dockerfile", ["compose", "kubernetes"]),
        (FileKind.DOCKERFILE, "db/Dockerfile", []),
    ],
)
def test_runtime_envs_success(sample, kind, file, expected):
    config, repo = sample

    assert runner.runtime_envs(config, repo, kind, Mutation(file, "", "")) == expected


@pytest.mark.parametrize(
    "envs, runtime", [(["kubernetes"], True), ([], False)], ids=["runtime", "none"]
)
def test_tool_command_success(envs, runtime):
    command = runner.tool_command(
        Path("t.yaml"), Path("repo"), Path(".work"), Path("out"), envs
    )

    assert command[:3] == [sys.executable, "-m", "iac_validator"]
    assert ("runtime" in command) is runtime
    assert command.count("--runtime-env") == len(envs)


@patch(RUNNER_SUBPROCESS_RUN)
def test_run_tool_success(mock_run, tmp_path):
    def fake_run(*_args, **_kwargs):
        (tmp_path / "sample-1.json").write_text("{}")
        return subprocess.CompletedProcess([], 1)

    mock_run.side_effect = fake_run

    summary, exit_code, duration = runner.run_tool(["tool"], tmp_path)

    assert summary == tmp_path / "sample-1.json"
    assert exit_code == 1
    assert duration >= 0
    assert (tmp_path / "output.log").is_file()


@patch(RUNNER_SUBPROCESS_RUN)
def test_run_tool_fail_when_timed_out(mock_run, tmp_path):
    mock_run.side_effect = subprocess.TimeoutExpired("tool", 1)

    assert runner.run_tool(["tool"], tmp_path)[:2] == (None, -1)


def _evaluation(sample, tmp_path):
    return runner.Evaluation(Path("targets/sample.yaml"), sample[0], tmp_path / "out")


def _fake_run_tool(command, report_dir):
    report_dir.mkdir(parents=True, exist_ok=True)
    if "--layer" in command:
        summary = report_dir / "sample.json"
        summary.write_text("{}")
        return summary, 0, 1.5
    return None, 1, 0.1


@patch(RUNNER_RUN_TOOL, side_effect=_fake_run_tool)
@patch(RUNNER_PREPARE_REPOSITORY)
def test_evaluation_run_success(mock_prepare, mock_run_tool, sample, tmp_path):
    mock_prepare.return_value = (sample[1], True)
    evaluation = _evaluation(sample, tmp_path)

    success = evaluation.run(get_operators(["M01", "M04", "M15-dockerfile"]), 2)
    again = evaluation.run(get_operators(["M01"]), 2)

    assert success is True and again is True
    records = [
        json.loads(line) for line in evaluation.results_path.read_text().splitlines()
    ]
    assert [record["run_id"] for record in records] == [
        "baseline-1",
        "baseline-2",
        "M01-kubernetes",
        "M04-compose",
        "M15-dockerfile",
    ]
    assert records[0]["runtime_envs"] == ["compose", "kubernetes"]
    assert records[2]["runtime_envs"] == ["kubernetes"]
    assert records[2]["mutation"]["site"] == "Service/db"
    assert mock_run_tool.call_count == 5
    assert not list((evaluation.out_dir / "work").iterdir())


@patch(RUNNER_RUN_TOOL, return_value=(None, 1, 0.1))
@patch(RUNNER_PREPARE_REPOSITORY)
def test_evaluation_run_success_when_not_applicable_or_error(
    mock_prepare, _mock_run_tool, tmp_path
):
    target = {**TARGET, "kubernetes": {"sources": []}}
    sample = make_repo(tmp_path, target)
    mock_prepare.return_value = (sample[1], True)
    evaluation = _evaluation(sample, tmp_path)

    evaluation.run(get_operators(["M01", "M04-compose"]), 0)

    records = [
        json.loads(line) for line in evaluation.results_path.read_text().splitlines()
    ]
    assert [record["status"] for record in records] == ["not_applicable", "error"]


@patch(RUNNER_RUN_TOOL, side_effect=_fake_run_tool)
@patch(RUNNER_PREPARE_REPOSITORY)
def test_evaluation_run_success_when_wait_timeout_given(
    mock_prepare, mock_run_tool, sample, tmp_path
):
    target = tmp_path / "sample.yaml"
    target.write_text(yaml.safe_dump(TARGET), encoding="utf-8")
    mock_prepare.return_value = (sample[1], True)
    evaluation = runner.Evaluation(target, sample[0], tmp_path / "out", 120)

    evaluation.run([], 1)

    command = mock_run_tool.call_args.args[0]
    run_target = Path(command[command.index("--target") + 1])
    assert run_target == evaluation.out_dir / "sample.target.yaml"
    data = yaml.safe_load(run_target.read_text(encoding="utf-8"))
    assert data["runtime"]["wait_timeout_in_sec"] == 120
    assert data["runtime"]["builds"] == TARGET["runtime"]["builds"]
    record = json.loads(evaluation.results_path.read_text().splitlines()[0])
    assert record["wait_timeout_in_sec"] == 120


def test_write_run_target_success_when_timeout_unchanged(sample, tmp_path):
    evaluation = runner.Evaluation(Path("t.yaml"), sample[0], tmp_path, None)

    assert evaluation.write_run_target() == Path("t.yaml")


@patch(RUNNER_PREPARE_REPOSITORY, return_value=(None, False))
def test_evaluation_run_fail_when_clone_fails(_mock_prepare, sample, tmp_path):
    assert _evaluation(sample, tmp_path).run(get_operators(), 1) is False
