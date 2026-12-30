"""Target configuration that describes how an IaC repository is validated."""

import re
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any

import yaml
from loguru import logger

COMMIT_PATTERN = re.compile(r"^[0-9a-f]{40}$")
REPOSITORY_PATTERN = re.compile(r"^https://[\w.-]+/[\w./-]+$")
DEFAULT_HTTP_STATUS = 200
# Severity levels of hadolint, most severe first
HADOLINT_LEVELS = ("error", "warning", "info", "style")
# Building the images of a target can take minutes before the services start
DEFAULT_WAIT_TIMEOUT_IN_SEC = 300
# Probe container that checks ports and connections inside service networks
DEFAULT_PROBE_IMAGE = (
    "busybox:1.37.0"
    "@sha256:a7dbc319b1438115a207e11930dc4bb3e643dcb3ec0bdd694bb36cd8fad289ec"
)
# Node image of the kind clusters, the default of kind v0.33.0
DEFAULT_KIND_NODE_IMAGE = (
    "kindest/node:v1.37.0"
    "@sha256:a1ed56cfb0e7b93589bdf97c8cd566405a265939e3620fc4f5de89adff580ae5"
)


class Layer(str, Enum):
    """Validation layers of the tool."""

    STATIC = "static"
    STRUCTURAL = "structural"
    RUNTIME = "runtime"

    def __str__(self) -> str:
        return str.__str__(self)


class RuntimeEnvironment(str, Enum):
    """Environments of the runtime layer."""

    COMPOSE = "compose"
    KUBERNETES = "kubernetes"

    def __str__(self) -> str:
        return str.__str__(self)


class KubernetesSourceType(str, Enum):
    """Packaging formats of Kubernetes resources."""

    PLAIN = "plain"
    KUSTOMIZE = "kustomize"
    HELM = "helm"

    def __str__(self) -> str:
        return str.__str__(self)


@dataclass(frozen=True)
class KubernetesSource:
    """Location and packaging format of Kubernetes resources.

    Every source is checked by the static and structural layers; the runtime
    layer deploys only the sources with deploy set, so that alternative
    packagings of the same application do not collide in one cluster.
    """

    type: KubernetesSourceType
    path: str
    values: tuple[str, ...] = ()
    release_name: str = ""
    namespace: str = ""
    deploy: bool = True


@dataclass(frozen=True)
class ComposeSettings:
    """Compose files and profiles that make up the Compose application."""

    files: tuple[str, ...]
    profiles: tuple[str, ...] = ()
    # Services the runtime layer does not start, e.g. ones that need credentials
    # of an external service; the static and structural layers still check them
    runtime_exclude: tuple[str, ...] = ()


@dataclass(frozen=True)
class ServiceExpectation:
    """Port and HTTP endpoint a service is expected to serve."""

    name: str
    port: int
    http_path: str = ""
    http_status: int = DEFAULT_HTTP_STATUS


@dataclass(frozen=True)
class ConnectionExpectation:
    """Network connection one service is expected to open to another."""

    source: str
    target: str
    port: int


@dataclass(frozen=True)
class StaticSettings:
    """Settings of the static analysis layer."""

    hadolint_failure_threshold: str = "error"
    kubernetes_version: str = ""
    schema_locations: tuple[str, ...] = ()
    ignore_missing_schemas: bool = False

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "StaticSettings":
        """Create the static analysis settings from the static block of the
        target configuration; an unknown hadolint level raises ValueError."""
        threshold = str(data.get("hadolint_failure_threshold", "error"))
        if threshold not in HADOLINT_LEVELS:
            raise ValueError(
                f"hadolint_failure_threshold must be one of {', '.join(HADOLINT_LEVELS)}."
                f" Got: {threshold}"
            )
        return cls(
            hadolint_failure_threshold=threshold,
            kubernetes_version=str(data.get("kubernetes_version", "")),
            schema_locations=tuple(data.get("schema_locations", [])),
            ignore_missing_schemas=bool(data.get("ignore_missing_schemas", False)),
        )


def _string_pairs(data: dict[str, Any] | None) -> tuple[tuple[str, str], ...]:
    """Get the items of a mapping as pairs of strings."""
    return tuple((str(key), str(value)) for key, value in (data or {}).items())


@dataclass(frozen=True)
class ImageBuild:
    """Image that the Compose files or Kubernetes manifests reference and that
    is built from the target repository instead of being pulled."""

    image: str
    context: str
    dockerfile: str = ""
    # Build argument name -> value
    args: tuple[tuple[str, str], ...] = ()

    @classmethod
    def from_dict(cls, image: str, data: dict[str, Any]) -> "ImageBuild":
        """Create the build of an image from its block in runtime.builds."""
        return cls(
            image=image,
            context=str(data["context"]),
            dockerfile=str(data.get("dockerfile", "")),
            args=_string_pairs(data.get("args")),
        )


@dataclass(frozen=True)
class PrepareStep:
    """Command that runs in a container on the target repository before the
    images are built, e.g. a build of the artifacts the Dockerfiles copy."""

    image: str
    command: tuple[str, ...]
    # Environment variable name -> value
    env: tuple[tuple[str, str], ...] = ()

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PrepareStep":
        """Create a step from its block in runtime.prepare."""
        command = data["command"]
        if not isinstance(command, list) or not command:
            raise ValueError(
                f"Command of a prepare step must be a list. Got: {command}"
            )
        return cls(
            image=str(data["image"]),
            command=tuple(str(argument) for argument in command),
            env=_string_pairs(data.get("env")),
        )


@dataclass(frozen=True)
class KubernetesRuntimeSettings:
    """Settings of the Kubernetes runtime layer on a kind cluster."""

    node_image: str = DEFAULT_KIND_NODE_IMAGE
    # Factor the CPU requests of the containers are multiplied by on the kind
    # cluster, so that the workloads fit on a small CI runner
    cpu_request_scale: float = 1.0

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "KubernetesRuntimeSettings":
        """Create the Kubernetes runtime settings from the runtime.kubernetes
        block of the target configuration."""
        if "builds" in data:
            raise ValueError("runtime.kubernetes.builds moved to runtime.builds.")
        cpu_request_scale = float(data.get("cpu_request_scale", 1.0))
        if not 0 < cpu_request_scale <= 1:
            raise ValueError(
                "runtime.kubernetes.cpu_request_scale must be greater than 0 and "
                "at most 1."
            )
        return cls(
            node_image=str(data.get("node_image", DEFAULT_KIND_NODE_IMAGE)),
            cpu_request_scale=cpu_request_scale,
        )


@dataclass(frozen=True)
class RuntimeSettings:
    """Settings of the runtime layer."""

    wait_timeout_in_sec: int = DEFAULT_WAIT_TIMEOUT_IN_SEC
    probe_image: str = DEFAULT_PROBE_IMAGE
    # Base image -> replacement used when building the service images
    base_image_overrides: tuple[tuple[str, str], ...] = ()
    prepare: tuple[PrepareStep, ...] = ()
    # Built once per run and used by the Compose and the Kubernetes runtime
    builds: tuple[ImageBuild, ...] = ()
    kubernetes: KubernetesRuntimeSettings = KubernetesRuntimeSettings()

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RuntimeSettings":
        """Create the runtime settings from the runtime block of the target
        configuration."""
        return cls(
            wait_timeout_in_sec=int(
                data.get("wait_timeout_in_sec", DEFAULT_WAIT_TIMEOUT_IN_SEC)
            ),
            probe_image=str(data.get("probe_image", DEFAULT_PROBE_IMAGE)),
            base_image_overrides=tuple(
                (str(image), str(replacement))
                for image, replacement in (
                    data.get("base_image_overrides") or {}
                ).items()
            ),
            prepare=tuple(
                PrepareStep.from_dict(step) for step in data.get("prepare") or []
            ),
            builds=tuple(
                ImageBuild.from_dict(str(image), build)
                for image, build in (data.get("builds") or {}).items()
            ),
            kubernetes=KubernetesRuntimeSettings.from_dict(
                data.get("kubernetes") or {}
            ),
        )


@dataclass(frozen=True)
class TargetConfig:
    """Validation settings of one target repository.

    Repo and commit are empty when the target validates an existing checkout
    given with --repo-dir, such as the repository of a CI job.
    """

    name: str
    repo: str
    commit: str
    dockerfiles: tuple[str, ...]
    compose: ComposeSettings | None
    kubernetes: tuple[KubernetesSource, ...]
    ignored_rules: frozenset[str]
    services: tuple[ServiceExpectation, ...]
    connections: tuple[ConnectionExpectation, ...]
    static: StaticSettings = StaticSettings()
    runtime: RuntimeSettings = RuntimeSettings()

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TargetConfig":
        """Create the target configuration from the parsed YAML document and
        validate its values.

        A missing required key raises KeyError and an invalid value raises
        ValueError.
        """
        repo = str(data.get("repo") or "")
        commit = str(data.get("commit") or "")
        if bool(repo) != bool(commit):
            raise ValueError("Repo and commit must be given together or both left out.")
        if commit and not COMMIT_PATTERN.match(commit):
            raise ValueError(f"Commit must be a full 40 character SHA. Got: {commit}")
        if repo and not REPOSITORY_PATTERN.match(repo):
            raise ValueError(f"Repository must be an HTTPS URL. Got: {repo}")

        compose_data = data.get("compose")
        compose = None
        if compose_data:
            compose = ComposeSettings(
                files=tuple(compose_data["files"]),
                profiles=tuple(compose_data.get("profiles", [])),
                runtime_exclude=tuple(compose_data.get("runtime_exclude", [])),
            )
        kubernetes = tuple(
            KubernetesSource(
                type=KubernetesSourceType(source["type"]),
                path=source["path"],
                values=tuple(source.get("values", [])),
                release_name=source.get("release_name", ""),
                namespace=source.get("namespace", ""),
                deploy=bool(source.get("deploy", True)),
            )
            for source in data.get("kubernetes", {}).get("sources", [])
        )
        expect = data.get("expect", {})
        services = tuple(
            ServiceExpectation(
                name=service["name"],
                port=int(service["port"]),
                http_path=service.get("http", {}).get("path", ""),
                http_status=int(
                    service.get("http", {}).get("status", DEFAULT_HTTP_STATUS)
                ),
            )
            for service in expect.get("services", [])
        )
        connections = tuple(
            ConnectionExpectation(
                source=connection["from"],
                target=connection["to"],
                port=int(connection["port"]),
            )
            for connection in expect.get("connections", [])
        )
        return cls(
            name=data["name"],
            repo=repo,
            commit=commit,
            dockerfiles=tuple(data.get("dockerfiles", [])),
            compose=compose,
            kubernetes=kubernetes,
            ignored_rules=frozenset(data.get("structural", {}).get("ignore", [])),
            static=StaticSettings.from_dict(data.get("static") or {}),
            runtime=RuntimeSettings.from_dict(data.get("runtime") or {}),
            services=services,
            connections=connections,
        )


def load_target_config(config_path: Path) -> tuple[TargetConfig | None, bool]:
    """Load and validate the target configuration from a YAML file."""
    logger.info(f"Loading the target configuration from {config_path}.")
    try:
        data = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        return TargetConfig.from_dict(data), True
    except (OSError, yaml.YAMLError) as ex:
        logger.error(
            f"Reading the target configuration {config_path} failed. Cause: {repr(ex)}"
        )
    except (KeyError, ValueError, TypeError, AttributeError) as ex:
        logger.error(
            f"Validating the target configuration {config_path} failed. Cause: {repr(ex)}"
        )
    return None, False
