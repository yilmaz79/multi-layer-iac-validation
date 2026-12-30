"""Sample target repository for the tests of the evaluation package."""

from pathlib import Path

import yaml

from iac_validator.config import TargetConfig

APP_DOCKERFILE = """FROM golang:1.25 AS build
RUN go build -o /app .
FROM alpine:3.22
COPY --from=build /app /app
USER app
EXPOSE 8080
"""
DB_DOCKERFILE = """ARG BASE=postgres:17
FROM $BASE
"""
COMPOSE = {
    "services": {
        "web": {
            "build": "./app",
            "ports": ["8080:8080"],
            "environment": {"DB_URL": "postgres://db:5432/app"},
            "depends_on": {"db": {"condition": "service_healthy"}},
        },
        "db": {
            "image": "postgres:17",
            "ports": ["5432:5432"],
            "healthcheck": {"test": ["CMD", "pg_isready"]},
        },
        "worker": {
            "build": {"context": ".", "dockerfile": "app/Dockerfile"},
            "environment": ["QUEUE=db"],
        },
        "ai": {"image": "ai:1.0"},
    },
    "volumes": {"data": {}},
}


def _deployment(name: str, image: str, port: int, env: list | None = None) -> dict:
    container = {
        "name": name,
        "image": image,
        "ports": [{"containerPort": port}],
        "readinessProbe": {"httpGet": {"path": "/", "port": port}},
        "env": env or [],
    }
    return {
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": {"name": name},
        "spec": {
            "replicas": 1,
            "selector": {"matchLabels": {"app": name}},
            "template": {
                "metadata": {"labels": {"app": name}},
                "spec": {"containers": [container]},
            },
        },
    }


def _service(name: str, port: int, target_port: int | str) -> dict:
    return {
        "apiVersion": "v1",
        "kind": "Service",
        "metadata": {"name": name},
        "spec": {
            "selector": {"app": name},
            "ports": [{"port": port, "targetPort": target_port}],
        },
    }


TARGET = {
    "name": "sample",
    "dockerfiles": ["app/Dockerfile", "db/Dockerfile"],
    "compose": {"files": ["docker-compose.yml"], "runtime_exclude": ["ai"]},
    "kubernetes": {
        "sources": [
            {"type": "plain", "path": "k8s"},
            {"type": "kustomize", "path": "kz/overlay"},
            {"type": "helm", "path": "chart", "release_name": "sample"},
            {"type": "plain", "path": "unused.yaml", "deploy": False},
        ]
    },
    "expect": {
        "services": [{"name": "web", "port": 8080}],
        "connections": [{"from": "web", "to": "db", "port": 5432}],
    },
    "runtime": {"builds": {"registry.example.com/web:1.0": {"context": "app"}}},
}


def write_yaml(path: Path, documents: list) -> None:
    """Write YAML documents, creating the parent directories."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump_all(documents, sort_keys=False), encoding="utf-8")


def make_repo(root: Path, target: dict | None = None) -> tuple[TargetConfig, Path]:
    """Create the sample repository and its target configuration."""
    repo = root / "repo"
    (repo / "app").mkdir(parents=True)
    (repo / "db").mkdir()
    (repo / "app" / "Dockerfile").write_text(APP_DOCKERFILE, encoding="utf-8")
    (repo / "db" / "Dockerfile").write_text(DB_DOCKERFILE, encoding="utf-8")
    write_yaml(repo / "docker-compose.yml", [COMPOSE])
    write_yaml(
        repo / "k8s" / "web.yaml",
        [
            _deployment(
                "web",
                "registry.example.com/web:1.0",
                8080,
                [{"name": "DB_HOST", "value": "db"}, {"name": "N", "value": 1}],
            ),
            _service("web", 80, 8080),
        ],
    )
    write_yaml(
        repo / "k8s" / "db.yaml",
        [_deployment("db", "postgres:17", 5432), _service("db", 5432, "pg")],
    )
    write_yaml(
        repo / "kz" / "base" / "kustomization.yaml",
        [{"resources": ["cache.yaml", "missing.yaml"]}],
    )
    write_yaml(
        repo / "kz" / "base" / "cache.yaml", [_deployment("cache", "redis:8", 6379)]
    )
    write_yaml(
        repo / "kz" / "overlay" / "kustomization.yaml",
        [{"resources": ["../base", "extra.yaml"]}],
    )
    write_yaml(repo / "kz" / "overlay" / "extra.yaml", [_service("cache", 6379, 6379)])
    return TargetConfig.from_dict(target or TARGET), repo
