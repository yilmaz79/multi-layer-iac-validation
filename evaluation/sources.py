"""Locates the IaC files of a target that the mutation operators edit and
reads and writes their YAML documents."""

from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from iac_validator.config import KubernetesSourceType, TargetConfig
from iac_validator.render import MANIFEST_SUFFIXES

KUSTOMIZATION_FILES = ("kustomization.yaml", "kustomization.yml", "Kustomization")
DOCKERFILE_NAME = "Dockerfile"


def load_documents(path: Path) -> list[Any]:
    """Read the non-empty YAML documents of a file."""
    text = path.read_text(encoding="utf-8")
    return [document for document in yaml.safe_load_all(text) if document]


def dump_documents(path: Path, documents: list[Any]) -> None:
    """Write YAML documents to a file, keeping the key order."""
    path.write_text(
        yaml.safe_dump_all(documents, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )


def _kustomization(directory: Path) -> Path | None:
    for name in KUSTOMIZATION_FILES:
        if (directory / name).is_file():
            return directory / name
    return None


def kustomize_files(directory: Path, seen: set[Path] | None = None) -> list[Path]:
    """Get the resource files a Kustomize directory includes, following the
    directories it references."""
    seen = set() if seen is None else seen
    directory = directory.resolve()
    kustomization = _kustomization(directory)
    if kustomization is None or directory in seen:
        return []
    seen.add(directory)
    data = load_documents(kustomization)
    if not data:
        return []
    entries = [*(data[0].get("resources") or []), *(data[0].get("bases") or [])]
    files: list[Path] = []
    for entry in entries:
        path = directory / str(entry)
        if path.is_dir():
            files += kustomize_files(path, seen)
        elif path.suffix in MANIFEST_SUFFIXES and path.is_file():
            files.append(path.resolve())
    return list(dict.fromkeys(files))


def kubernetes_files(config: TargetConfig, repo_dir: Path) -> list[Path]:
    """Get the manifest files of the deployed plain and Kustomize sources.
    Helm templates are not YAML until rendered, so they are not edited."""
    files: list[Path] = []
    for source in (source for source in config.kubernetes if source.deploy):
        path = repo_dir / source.path
        if source.type == KubernetesSourceType.KUSTOMIZE:
            files += kustomize_files(path)
        elif source.type == KubernetesSourceType.PLAIN and path.is_dir():
            files += sorted(
                file.resolve()
                for file in path.rglob("*")
                if file.suffix in MANIFEST_SUFFIXES
            )
        elif source.type == KubernetesSourceType.PLAIN and path.is_file():
            files.append(path.resolve())
    return list(dict.fromkeys(files))


def compose_file(config: TargetConfig, repo_dir: Path) -> Path | None:
    """Get the first Compose file of the target."""
    if config.compose is None or not config.compose.files:
        return None
    return repo_dir / config.compose.files[0]


def _build_dockerfile(context: str, dockerfile: str) -> str:
    """Get the repository path of the Dockerfile a build uses."""
    if not dockerfile:
        return _normalize(PurePosixPath(context) / DOCKERFILE_NAME)
    return _normalize(PurePosixPath(dockerfile))


def _compose_dockerfiles(config: TargetConfig, repo_dir: Path) -> set[str]:
    path = compose_file(config, repo_dir)
    if config.compose is None or path is None or not path.is_file():
        return set()
    documents = load_documents(path)
    services = (documents[0].get("services") or {}) if documents else {}
    base = PurePosixPath(config.compose.files[0]).parent
    dockerfiles = set()
    for name, service in services.items():
        build = (service or {}).get("build")
        if name in config.compose.runtime_exclude or build is None:
            continue
        if isinstance(build, str):
            build = {"context": build}
        context = base / str(build.get("context", "."))
        dockerfile = build.get("dockerfile", "")
        dockerfiles.add(
            _build_dockerfile(
                str(context), str(context / dockerfile) if dockerfile else ""
            )
        )
    return dockerfiles


def _normalize(path: PurePosixPath) -> str:
    parts: list[str] = []
    for part in path.parts:
        if part == "..":
            parts = parts[:-1]
        elif part not in (".", ""):
            parts.append(part)
    return "/".join(parts)


def built_dockerfiles(config: TargetConfig, repo_dir: Path) -> list[str]:
    """Get the Dockerfiles of the target that the runtime layer builds, in
    the order of the target configuration."""
    built = _compose_dockerfiles(config, repo_dir) | {
        _build_dockerfile(build.context, build.dockerfile)
        for build in config.runtime.builds
    }
    return [
        dockerfile
        for dockerfile in config.dockerfiles
        if _normalize(PurePosixPath(dockerfile)) in built
    ]
