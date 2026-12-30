"""Entry point of the IaC validator."""

import sys
from datetime import UTC, datetime

from loguru import logger

from iac_validator import cli, plugin, render, report
from iac_validator.config import load_target_config

# Exit codes
EXIT_SUCCESS = 0
EXIT_FAILURE = 1


def main() -> int:
    """Main logic."""
    args = cli.parse_args()

    if args.dry_run:
        logger.info("[DRY-RUN] Running in dry-run mode.")

    config, success = load_target_config(args.target)
    if not success or config is None:
        return EXIT_FAILURE

    repository_dir, success = render.prepare_repository(
        config, args.work_dir, args.dry_run, args.repo_dir
    )
    if not success:
        return EXIT_FAILURE
    if repository_dir is None:
        logger.info(
            "[DRY-RUN] Skipping the validation because the repository is not cloned."
        )
        return EXIT_SUCCESS

    report_path = args.report_dir / f"{config.name}-junit.xml"
    summary_path = report.get_summary_path(
        args.report_dir, config.name, datetime.now(UTC)
    )
    if not plugin.run_layers(
        args.target,
        args.layers,
        args.work_dir,
        report_path,
        summary_path=summary_path,
        repo_dir=args.repo_dir,
        runtime_envs=args.runtime_envs,
    ):
        return EXIT_FAILURE

    return EXIT_SUCCESS


if __name__ == "__main__":
    sys.exit(main())
