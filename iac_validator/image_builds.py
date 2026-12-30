"""Images built from the target repository for the runtime layer: the prepare
steps that produce their artifacts, the builds and the matching of the image
references in Compose files and Kubernetes manifests."""

from pathlib import Path

from loguru import logger

from iac_validator.config import ImageBuild, PrepareStep, TargetConfig
from iac_validator.helpers import DockerImageHelper
from iac_validator.images import DEFAULT_TAG, parse_image_reference

BUILD_TAG_PREFIX = "iacval"
DIGEST_LENGTH = 12
# Docker Hub names that refer to the same image
DOCKER_HUB_PREFIXES = ("docker.io/", "index.docker.io/")
OFFICIAL_IMAGE_PREFIX = "library/"
# Mount points of a prepare step container
REPOSITORY_MOUNT = "/src"
CACHE_MOUNT = "/cache"
# A prepare step such as a Maven build may download its dependencies first
PREPARE_TIMEOUT_IN_SEC = 1800


def normalize_image(reference: str) -> tuple[str, str]:
    """Get the name and tag that identify an image reference, so that for
    example docker.io/library/redis:latest and redis are the same image."""
    image = parse_image_reference(reference)
    name = image.name
    for prefix in DOCKER_HUB_PREFIXES:
        name = name.removeprefix(prefix)
    name = name.removeprefix(OFFICIAL_IMAGE_PREFIX)
    return name, image.tag or DEFAULT_TAG


def find_replacement(reference: str, replacements: dict[str, str]) -> str:
    """Get the built image that replaces a reference, or an empty string."""
    key = normalize_image(reference)
    for image, tag in replacements.items():
        if normalize_image(image) == key:
            return tag
    return ""


def build_tag(config: TargetConfig, build: ImageBuild) -> str:
    """Get the tag of an image built from the target repository."""
    name = parse_image_reference(build.image).name.rsplit("/", 1)[-1]
    version = config.commit[:DIGEST_LENGTH] or "local"
    return f"{BUILD_TAG_PREFIX}/{config.name}-{name}:{version}"


def run_prepare_step(step: PrepareStep, repository_dir: Path, cache_dir: Path) -> bool:
    """Run a prepare step with the repository mounted as its working
    directory and a persistent cache directory as its home."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    return DockerImageHelper.run_container(
        step.image,
        step.command,
        [
            (repository_dir.resolve(), REPOSITORY_MOUNT),
            (cache_dir.resolve(), CACHE_MOUNT),
        ],
        [("HOME", CACHE_MOUNT), *step.env],
        REPOSITORY_MOUNT,
        PREPARE_TIMEOUT_IN_SEC,
    )


def build_images(
    config: TargetConfig, repository_dir: Path, work_dir: Path
) -> tuple[dict[str, str], bool]:
    """Run the prepare steps, build the configured images and get the tags
    that replace their references."""
    cache_dir = work_dir / f"{config.name}-prepare-cache"
    for step in config.runtime.prepare:
        if not run_prepare_step(step, repository_dir, cache_dir):
            return {}, False
    replacements = {}
    for build in config.runtime.builds:
        tag = build_tag(config, build)
        dockerfile = repository_dir / build.dockerfile if build.dockerfile else None
        if not DockerImageHelper.build(
            tag, repository_dir / build.context, dockerfile, build.args
        ):
            return {}, False
        replacements[build.image] = tag
    if replacements:
        logger.info(f"Images built from the repository: {replacements}")
    return replacements, True
