from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import pytest

from iac_validator import image_builds
from iac_validator.config import ImageBuild, PrepareStep, RuntimeSettings
from tests.conftest import TEST_COMMIT

IMAGE_BUILDS_RUN_CONTAINER = (
    "iac_validator.image_builds.DockerImageHelper.run_container"
)
IMAGE_BUILDS_BUILD = "iac_validator.image_builds.DockerImageHelper.build"
TEST_STEP = PrepareStep(
    image="test-jdk:1.0",
    command=("./mvnw", "package"),
    env=(("MAVEN_OPTS", "-Duser.home=/cache"),),
)
TEST_BUILD = ImageBuild(
    image="test-group/test-app",
    context="test-app/target",
    dockerfile="docker/Dockerfile",
    args=(("ARTIFACT_NAME", "test-app-1.0"),),
)


@pytest.mark.parametrize(
    "reference, expected",
    [
        ("redis", ("redis", "latest")),
        ("docker.io/library/redis:latest", ("redis", "latest")),
        ("index.docker.io/test-group/test-app:1.0", ("test-group/test-app", "1.0")),
        (
            "registry.example.com:5000/test-app",
            ("registry.example.com:5000/test-app", "latest"),
        ),
        ("test-app:1.0@sha256:abc", ("test-app", "1.0")),
    ],
)
def test_normalize_image_success(reference, expected):
    assert image_builds.normalize_image(reference) == expected


@pytest.mark.parametrize(
    "reference, expected",
    [
        ("docker.io/test-group/test-app:latest", "iacval/test-app:1"),
        ("test-group/test-app", "iacval/test-app:1"),
        ("test-group/test-app:2.0", ""),
        ("test-group/test-worker", ""),
    ],
)
def test_find_replacement_success(reference, expected):
    replacements = {"test-group/test-app": "iacval/test-app:1"}

    assert image_builds.find_replacement(reference, replacements) == expected


def test_build_tag_success(target_config):
    assert (
        image_builds.build_tag(target_config, TEST_BUILD)
        == f"iacval/test-project-test-app:{TEST_COMMIT[:12]}"
    )


def test_build_tag_success_when_commit_missing(target_config):
    config = replace(target_config, repo="", commit="")

    assert (
        image_builds.build_tag(config, TEST_BUILD)
        == "iacval/test-project-test-app:local"
    )


@patch(IMAGE_BUILDS_RUN_CONTAINER)
def test_run_prepare_step_success(mock_run_container, tmp_path):
    mock_run_container.return_value = True
    cache_dir = tmp_path / "cache"

    assert image_builds.run_prepare_step(TEST_STEP, tmp_path, cache_dir) is True
    assert cache_dir.is_dir()
    mock_run_container.assert_called_once_with(
        "test-jdk:1.0",
        ("./mvnw", "package"),
        [(tmp_path.resolve(), "/src"), (cache_dir.resolve(), "/cache")],
        [("HOME", "/cache"), ("MAVEN_OPTS", "-Duser.home=/cache")],
        "/src",
        image_builds.PREPARE_TIMEOUT_IN_SEC,
    )


def _config(target_config, prepare=(), builds=()):
    runtime = RuntimeSettings(prepare=prepare, builds=builds)
    return replace(target_config, runtime=runtime)


@patch(IMAGE_BUILDS_BUILD)
@patch(IMAGE_BUILDS_RUN_CONTAINER)
def test_build_images_success(mock_run_container, mock_build, target_config, tmp_path):
    mock_run_container.return_value = True
    mock_build.return_value = True
    config = _config(target_config, (TEST_STEP,), (TEST_BUILD,))

    images, success = image_builds.build_images(config, Path("repo"), tmp_path)

    assert success is True
    tag = f"iacval/test-project-test-app:{TEST_COMMIT[:12]}"
    assert images == {"test-group/test-app": tag}
    assert mock_run_container.call_args.args[2][1] == (
        (tmp_path / "test-project-prepare-cache").resolve(),
        "/cache",
    )
    mock_build.assert_called_once_with(
        tag,
        Path("repo") / "test-app/target",
        Path("repo") / "docker/Dockerfile",
        (("ARTIFACT_NAME", "test-app-1.0"),),
    )


@patch(IMAGE_BUILDS_BUILD)
@patch(IMAGE_BUILDS_RUN_CONTAINER)
def test_build_images_success_when_nothing_configured(
    mock_run_container, mock_build, target_config, tmp_path
):
    images, success = image_builds.build_images(
        _config(target_config), Path("repo"), tmp_path
    )

    assert (images, success) == ({}, True)
    mock_run_container.assert_not_called()
    mock_build.assert_not_called()


@pytest.mark.parametrize("prepared, built", [(False, True), (True, False)])
@patch(IMAGE_BUILDS_BUILD)
@patch(IMAGE_BUILDS_RUN_CONTAINER)
def test_build_images_fail(
    mock_run_container, mock_build, target_config, tmp_path, prepared, built
):
    mock_run_container.return_value = prepared
    mock_build.return_value = built
    config = _config(target_config, (TEST_STEP,), (TEST_BUILD,))

    assert image_builds.build_images(config, Path("repo"), tmp_path) == ({}, False)
    assert mock_build.called is prepared
