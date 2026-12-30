"""Command line of the fault injection evaluation.

Run the baseline and the mutants of a target:
    python -m evaluation run --target targets/voting-app.yaml
Build the result tables of all targets:
    python -m evaluation summarize
"""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from loguru import logger

from evaluation import analysis
from evaluation.catalog import get_operators
from evaluation.runner import Evaluation
from iac_validator.config import load_target_config

EXIT_SUCCESS = 0
EXIT_FAILURE = 1
DEFAULT_OUT_DIR = Path(".work/eval")
DEFAULT_BASELINE_RUNS = 3


def parse_args(arguments: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse command line arguments."""
    parser = argparse.ArgumentParser(description="Fault injection evaluation.")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    commands = parser.add_subparsers(dest="command", required=True)
    run_parser = commands.add_parser(
        "run", help="Run the baseline and the mutants of a target."
    )
    run_parser.add_argument("--target", type=Path, required=True)
    run_parser.add_argument(
        "--operators",
        default="",
        help="Comma-separated operator codes or mutant ids (default: all).",
    )
    run_parser.add_argument(
        "--wait-timeout",
        type=int,
        default=None,
        help="Runtime wait timeout (s) of the runs instead of the configured one.",
    )
    run_parser.add_argument("--baseline-runs", type=int, default=DEFAULT_BASELINE_RUNS)
    commands.add_parser("summarize", help="Write the result tables of all targets.")
    return parser.parse_args(arguments)


def run(args: argparse.Namespace) -> int:
    """Run the evaluation of one target."""
    config, success = load_target_config(args.target)
    if not success or config is None:
        return EXIT_FAILURE
    codes = [code.strip() for code in args.operators.split(",") if code.strip()]
    evaluation = Evaluation(args.target, config, args.out_dir, args.wait_timeout)
    if not evaluation.run(get_operators(codes), args.baseline_runs):
        return EXIT_FAILURE
    logger.success(f"Results of {config.name} are in {evaluation.results_path}.")
    return EXIT_SUCCESS


def summarize(args: argparse.Namespace) -> int:
    """Write the result tables of all targets."""
    rows, baselines = analysis.analyze(args.out_dir)
    if not rows:
        logger.error(f"No results found in {args.out_dir}.")
        return EXIT_FAILURE
    analysis.write_csv(rows, args.out_dir / "mutants.csv")
    analysis.write_markdown(rows, baselines, args.out_dir / "results.md")
    logger.success(f"Wrote the result tables to {args.out_dir}.")
    return EXIT_SUCCESS


def main(arguments: Sequence[str] | None = None) -> int:
    """Main logic."""
    args = parse_args(arguments)
    return run(args) if args.command == "run" else summarize(args)


if __name__ == "__main__":
    sys.exit(main())
