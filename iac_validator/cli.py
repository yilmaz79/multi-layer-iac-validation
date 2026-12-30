"""Command line arguments of the IaC validator."""

import argparse
from collections.abc import Sequence
from pathlib import Path

from iac_validator import log_config
from iac_validator.config import Layer, RuntimeEnvironment


class ValidateFile(argparse.Action):
    """Validate that the given path points to an existing file."""

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: str | Sequence | None,
        option_string: str | None = None,
    ) -> None:
        if not Path(str(values)).is_file():
            parser.error(f"Please enter the path of an existing file. Got: {values}")
        setattr(namespace, self.dest, Path(str(values)))


def parse_args(arguments: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse command line arguments."""
    parser_main = argparse.ArgumentParser(
        description="Validate the IaC files of a target repository with pytest."
    )
    parser_main.add_argument(
        "--target",
        dest="target",
        required=True,
        action=ValidateFile,
        help="Path of the target configuration YAML file.",
    )
    parser_main.add_argument(
        "--layer",
        dest="layers",
        action="append",
        choices=[str(layer) for layer in Layer],
        default=None,
        help="Validation layer to run; repeat the flag for several layers (default: all layers).",
    )
    parser_main.add_argument(
        "--runtime-env",
        dest="runtime_envs",
        action="append",
        choices=[str(environment) for environment in RuntimeEnvironment],
        default=None,
        help="Environment of the runtime layer to run; repeat the flag for several "
        "environments (default: all environments).",
    )
    parser_main.add_argument(
        "--work-dir",
        dest="work_dir",
        type=Path,
        default=Path(".work"),
        help="Directory the target repositories are cloned into.",
    )
    parser_main.add_argument(
        "--repo-dir",
        dest="repo_dir",
        type=Path,
        default=None,
        help="Existing checkout to validate as it is instead of cloning the repo of the target, "
        "e.g. the repository of a CI job.",
    )
    parser_main.add_argument(
        "--report-dir",
        dest="report_dir",
        type=Path,
        default=Path("reports"),
        help="Directory the JUnit XML report and the JSON summary are written to.",
    )
    parser_main.add_argument(
        "--dry-run",
        dest="dry_run",
        action="store_const",
        const=True,
        default=False,
        help="do NOT apply changes (default: do apply)",
    )
    package_name = __package__.split(".", maxsplit=1)[0]
    log_config.add_logger_arguments(
        parser_main, "INFO", "DEBUG", f"log/{package_name}.log"
    )
    args = parser_main.parse_args(args=arguments)
    if args.layers is None:
        args.layers = [str(layer) for layer in Layer]
    if args.runtime_envs is None:
        args.runtime_envs = [str(environment) for environment in RuntimeEnvironment]
    log_config.loguru_init(args.loglevel_cmdline, args.logpath, args.loglevel)
    return args
