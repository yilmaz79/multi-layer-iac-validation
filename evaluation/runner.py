"""Runs the validator against baseline copies and mutants of a target and
records one JSON line per run."""

import json
import os
import shutil
import stat
import subprocess
import sys
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

import yaml
from loguru import logger

from evaluation import sources
from evaluation.operators import FileKind, Mutation, MutationContext, Operator
from iac_validator.config import Layer, RuntimeEnvironment, TargetConfig
from iac_validator.render import prepare_repository

RESULTS_FILE = "results.jsonl"
TOOL_TIMEOUT_IN_SEC = 3 * 60 * 60
BASELINE = "baseline"
STATUS_DONE = "done"
STATUS_NOT_APPLICABLE = "not_applicable"
STATUS_ERROR = "error"


def _remove_readonly(function: Any, path: str, _error: Any) -> None:
    """Make a read-only file (e.g. a Git object on Windows) writable and
    retry removing it."""
    os.chmod(path, stat.S_IWRITE)
    function(path)


def remove_tree(path: Path) -> None:
    """Remove a directory tree, read-only files included."""
    if path.exists():
        shutil.rmtree(path, onexc=_remove_readonly)


def copy_repository(source: Path, destination: Path) -> Path:
    """Copy a checkout to a fresh directory."""
    remove_tree(destination)
    shutil.copytree(source, destination, symlinks=True)
    return destination


def available_envs(config: TargetConfig) -> list[str]:
    """Get the runtime environments the target configures."""
    envs = []
    if config.compose is not None:
        envs.append(str(RuntimeEnvironment.COMPOSE))
    if any(source.deploy for source in config.kubernetes):
        envs.append(str(RuntimeEnvironment.KUBERNETES))
    return envs


def runtime_envs(
    config: TargetConfig, repo_dir: Path, kind: FileKind, mutation: Mutation
) -> list[str]:
    """Get the runtime environments a mutation of the given file kind can
    affect: a Compose file only Compose, a manifest only Kubernetes, a
    Dockerfile both if the runtime layer builds it, otherwise none."""
    envs = available_envs(config)
    if kind == FileKind.COMPOSE:
        return [env for env in envs if env == RuntimeEnvironment.COMPOSE]
    if kind == FileKind.KUBERNETES:
        return [env for env in envs if env == RuntimeEnvironment.KUBERNETES]
    if kind == FileKind.DOCKERFILE:
        built = sources.built_dockerfiles(config, repo_dir)
        return envs if mutation.file in built else []
    return envs


def tool_command(  # pylint: disable=too-many-arguments
    target: Path,
    repo_dir: Path,
    work_dir: Path,
    report_dir: Path,
    envs: list[str],
) -> list[str]:
    """Get the command line of the validator for one run."""
    layers = [str(Layer.STATIC), str(Layer.STRUCTURAL)]
    if envs:
        layers.append(str(Layer.RUNTIME))
    command = [
        sys.executable,
        "-m",
        "iac_validator",
        "--target",
        str(target),
        "--repo-dir",
        str(repo_dir),
        "--work-dir",
        str(work_dir),
        "--report-dir",
        str(report_dir),
    ]
    for layer in layers:
        command += ["--layer", layer]
    for env in envs:
        command += ["--runtime-env", env]
    return command


def run_tool(command: list[str], report_dir: Path) -> tuple[Path | None, int, float]:
    """Run the validator, keep its output next to its reports and get the
    JSON summary, the exit code and the duration (s)."""
    report_dir.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    with (report_dir / "output.log").open("w", encoding="utf-8") as output:
        try:
            exit_code = subprocess.run(
                command,
                stdout=output,
                stderr=subprocess.STDOUT,
                timeout=TOOL_TIMEOUT_IN_SEC,
                check=False,
            ).returncode
        except subprocess.TimeoutExpired:
            logger.error(f"The validator timed out after {TOOL_TIMEOUT_IN_SEC} s.")
            exit_code = -1
    duration = round(time.perf_counter() - started, 3)
    summaries = sorted(report_dir.glob("*.json"))
    return (summaries[-1] if summaries else None), exit_code, duration


class Evaluation:
    """Baseline runs and mutants of one target."""

    def __init__(
        self,
        target: Path,
        config: TargetConfig,
        out_dir: Path,
        wait_timeout: int | None = None,
    ) -> None:
        self.target = target
        self.config = config
        self.out_dir = out_dir / config.name
        self.work_dir = Path(".work")
        self.wait_timeout = wait_timeout or config.runtime.wait_timeout_in_sec
        self.run_target = target

    def write_run_target(self) -> Path:
        """Get the target configuration the runs use: a copy with the wait
        timeout of the evaluation when it differs from the configured one."""
        if self.wait_timeout == self.config.runtime.wait_timeout_in_sec:
            return self.target
        data = yaml.safe_load(self.target.read_text(encoding="utf-8"))
        data.setdefault("runtime", {})["wait_timeout_in_sec"] = self.wait_timeout
        path = self.out_dir / f"{self.config.name}.target.yaml"
        self.out_dir.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
        return path

    @property
    def results_path(self) -> Path:
        """Get the JSON lines file of the results."""
        return self.out_dir / RESULTS_FILE

    def completed(self) -> set[str]:
        """Get the run ids that already have a result."""
        if not self.results_path.is_file():
            return set()
        lines = self.results_path.read_text(encoding="utf-8").splitlines()
        return {json.loads(line)["run_id"] for line in lines if line.strip()}

    def record(self, result: dict[str, Any]) -> None:
        """Append a result."""
        self.out_dir.mkdir(parents=True, exist_ok=True)
        with self.results_path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(result, ensure_ascii=False) + "\n")

    def prepare(self) -> Path | None:
        """Get the checkout of the target at its pinned commit."""
        repo_dir, success = prepare_repository(self.config, self.work_dir, False)
        return repo_dir if success else None

    def _run(self, run_id: str, repo_dir: Path, envs: list[str]) -> dict[str, Any]:
        report_dir = self.out_dir / "runs" / run_id
        remove_tree(report_dir)
        command = tool_command(
            self.run_target, repo_dir, self.work_dir, report_dir, envs
        )
        logger.info(f"Running {run_id} of {self.config.name} (runtime: {envs}).")
        summary, exit_code, duration = run_tool(command, report_dir)
        return {
            "status": STATUS_DONE if summary else STATUS_ERROR,
            "summary": summary.as_posix() if summary else "",
            "exit_code": exit_code,
            "duration_in_sec": duration,
            "runtime_envs": envs,
            "wait_timeout_in_sec": self.wait_timeout,
        }

    def run_baseline(self, checkout: Path, index: int) -> None:
        """Validate an unchanged copy of the checkout."""
        run_id = f"{BASELINE}-{index}"
        copy = copy_repository(checkout, self.out_dir / "work" / run_id)
        try:
            result = self._run(run_id, copy, available_envs(self.config))
        finally:
            remove_tree(copy)
        self.record({"run_id": run_id, "kind": BASELINE, **result})

    def run_mutant(self, checkout: Path, operator: Operator) -> None:
        """Inject the defect of an operator into a copy and validate it."""
        run_id = operator.mutant_id
        copy = copy_repository(checkout, self.out_dir / "work" / run_id)
        base = {
            "run_id": run_id,
            "kind": "mutant",
            "operator": operator.code,
            "file_kind": str(operator.kind),
            "category": operator.category,
            "description": operator.description,
            "expected": operator.expected,
        }
        try:
            mutation = operator.apply(MutationContext(self.config, copy))
            if mutation is None:
                self.record({**base, "status": STATUS_NOT_APPLICABLE})
                return
            envs = runtime_envs(self.config, copy, operator.kind, mutation)
            result = self._run(run_id, copy, envs)
        finally:
            remove_tree(copy)
        self.record({**base, "mutation": asdict(mutation), **result})

    def run(self, operators: list[Operator], baseline_runs: int) -> bool:
        """Run the missing baseline runs and mutants."""
        checkout = self.prepare()
        if checkout is None:
            return False
        self.run_target = self.write_run_target()
        done = self.completed()
        for index in range(1, baseline_runs + 1):
            if f"{BASELINE}-{index}" not in done:
                self.run_baseline(checkout, index)
        for operator in operators:
            if operator.mutant_id not in done:
                self.run_mutant(checkout, operator)
        return True
