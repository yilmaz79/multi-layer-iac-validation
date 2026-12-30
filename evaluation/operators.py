"""Mutation operators that inject one IaC defect into a copy of a target
repository. Each operator is mapped to a Gang of Eight defect category, picks
its site deterministically and returns None when the target has no site."""

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any

import yaml

from evaluation import sources
from iac_validator.config import TargetConfig
from iac_validator.images import parse_image_reference
from iac_validator.kubernetes import pod_template

PORT_SHIFT = 1000
MAX_PORT = 65535
NAME_SUFFIX = "-iacval"
MISSING_SERVICE = "iacval-missing"
MISSING_TAG = "iacval-missing"
LATEST_TAG = "latest"
FAILING_HEALTHCHECK = ["CMD-SHELL", "exit 1"]
INVALID_REPLICAS = "two"
INVALID_INSTRUCTION = "RUNN echo iacval"
PROBE_KEYS = ("readinessProbe", "livenessProbe", "startupProbe")
PROBE_HANDLERS = ("httpGet", "tcpSocket", "grpc")
TOP_LEVEL_KEY = re.compile(r"^[A-Za-z_][\w.-]*:")
FROM_LINE = re.compile(r"^(\s*FROM\s+)((?:--\S+\s+)*)(\S+)(.*)$", re.IGNORECASE)
USER_LINE = re.compile(r"^\s*USER\s+(\S+)", re.IGNORECASE)
ROOT_USERS = ("root", "0", "0:0", "root:root")


class FileKind(str, Enum):
    """Kind of IaC file an operator edits; selects the runtime environment."""

    COMPOSE = "compose"
    KUBERNETES = "kubernetes"
    DOCKERFILE = "dockerfile"
    # Compose and Kubernetes files together
    YAML = "yaml"

    def __str__(self) -> str:
        return str.__str__(self)


@dataclass(frozen=True)
class Mutation:
    """Defect injected into one file of a repository copy."""

    file: str
    site: str
    change: str


@dataclass(frozen=True)
class MutationContext:
    """Target configuration and the repository copy to mutate."""

    config: TargetConfig
    repo_dir: Path

    def relative(self, path: Path) -> str:
        """Get the repository path of a file."""
        return path.resolve().relative_to(self.repo_dir.resolve()).as_posix()

    def expected_names(self) -> list[str]:
        """Get the service names the expectations of the target use, the
        connection targets first."""
        names = [connection.target for connection in self.config.connections]
        names += [service.name for service in self.config.services]
        names += [connection.source for connection in self.config.connections]
        return list(dict.fromkeys(names))


@dataclass(frozen=True)
class Operator:
    """Mutation operator with its defect category and expected detection."""

    code: str
    kind: FileKind
    category: str
    description: str
    expected: str
    apply: Callable[[MutationContext], Mutation | None]

    @property
    def mutant_id(self) -> str:
        """Get the identifier of the mutant of this operator."""
        return f"{self.code}-{self.kind}"


# Kubernetes helpers ---------------------------------------------------------


@dataclass
class ManifestSite:
    """Resource of a manifest file together with the documents of the file."""

    path: Path
    documents: list[Any]
    index: int

    @property
    def content(self) -> dict[str, Any]:
        """Get the resource."""
        return self.documents[self.index]

    @property
    def name(self) -> str:
        """Get the kind and name of the resource."""
        metadata = self.content.get("metadata") or {}
        return f"{self.content.get('kind', '')}/{metadata.get('name', '')}"

    def save(self) -> None:
        """Write the documents back to the file."""
        sources.dump_documents(self.path, self.documents)


def manifest_sites(context: MutationContext, kind: str = "") -> Iterator[ManifestSite]:
    """Iterate over the resources of the deployed manifest files."""
    for path in sources.kubernetes_files(context.config, context.repo_dir):
        documents = sources.load_documents(path)
        for index, document in enumerate(documents):
            if isinstance(document, dict) and kind in ("", document.get("kind")):
                yield ManifestSite(path, documents, index)


def _ordered_by_name(
    sites: list[ManifestSite], context: MutationContext
) -> list[ManifestSite]:
    """Order sites so that resources named in the expectations come first."""
    names = context.expected_names()

    def key(site: ManifestSite) -> int:
        name = (site.content.get("metadata") or {}).get("name", "")
        return names.index(name) if name in names else len(names)

    return sorted(sites, key=key)


def pod_containers(site: ManifestSite, init: bool = False) -> list[dict[str, Any]]:
    """Get the containers of a resource with a pod template."""
    template = pod_template(site.content.get("kind", ""), site.content)
    if template is None:
        return []
    spec = template.get("spec") or {}
    init_containers = spec.get("initContainers") or [] if init else []
    return [*init_containers, *(spec.get("containers") or [])]


def _shift_port(port: int) -> int:
    return port + PORT_SHIFT if port + PORT_SHIFT <= MAX_PORT else port - PORT_SHIFT


def _shift(value: Any) -> Any:
    """Get a wrong value for a numeric or named port."""
    if isinstance(value, int):
        return _shift_port(value)
    return f"{value}{NAME_SUFFIX}"


def _change(field_name: str, before: Any, after: Any) -> str:
    return f"{field_name}: {before} -> {after}"


def _built_images(context: MutationContext) -> set[str]:
    """Get the image names the runtime layer builds instead of pulling."""
    return {
        parse_image_reference(build.image).name
        for build in context.config.runtime.builds
    }


def _pinned_external(image: str, built: set[str]) -> bool:
    reference = parse_image_reference(image)
    return (
        bool(reference.tag)
        and reference.tag != LATEST_TAG
        and not reference.digest
        and reference.name not in built
    )


# Compose helpers ------------------------------------------------------------


@dataclass
class ComposeSite:
    """Compose file with its parsed document."""

    path: Path
    documents: list[Any]

    @property
    def services(self) -> dict[str, Any]:
        """Get the services of the Compose file."""
        return self.documents[0].get("services") or {}

    def save(self) -> None:
        """Write the document back to the file."""
        sources.dump_documents(self.path, self.documents)


def compose_site(context: MutationContext) -> ComposeSite | None:
    """Get the Compose file of the target, or None without one."""
    path = sources.compose_file(context.config, context.repo_dir)
    if path is None or not path.is_file():
        return None
    documents = sources.load_documents(path)
    return ComposeSite(path, documents) if documents else None


def compose_services(context: MutationContext, site: ComposeSite) -> list[str]:
    """Get the services the runtime layer starts, the expected ones first."""
    excluded = (
        set(context.config.compose.runtime_exclude) if context.config.compose else set()
    )
    names = [name for name in site.services if name not in excluded]
    expected = context.expected_names()
    return sorted(
        names,
        key=lambda name: expected.index(name) if name in expected else len(expected),
    )


def _port_parts(entry: Any) -> tuple[str, int] | None:
    """Get the host part and the container port of a short-syntax port."""
    text = str(entry)
    host, _, container = text.rpartition(":")
    container_port = container.split("/", 1)[0]
    if not container_port.isdigit():
        return None
    return host, int(container_port)


# Operators ------------------------------------------------------------------


def reserialize(context: MutationContext) -> Mutation | None:
    """M00: rewrite every edited YAML file without changing its content, to
    show that the editing method itself is not detected."""
    files = sources.kubernetes_files(context.config, context.repo_dir)
    compose = sources.compose_file(context.config, context.repo_dir)
    if compose is not None and compose.is_file():
        files.append(compose)
    for path in files:
        sources.dump_documents(path, sources.load_documents(path))
    if not files:
        return None
    return Mutation(
        file=", ".join(context.relative(path) for path in files),
        site="all edited YAML files",
        change="re-serialized without changes",
    )


def _service_sites(context: MutationContext) -> list[ManifestSite]:
    sites = [
        site
        for site in manifest_sites(context, "Service")
        if (site.content.get("spec") or {}).get("selector")
        and (site.content.get("spec") or {}).get("ports")
    ]
    return _ordered_by_name(sites, context)


def wrong_target_port(context: MutationContext) -> Mutation | None:
    """M01: point a Service to a port its pods do not serve."""
    for site in _service_sites(context):
        port = site.content["spec"]["ports"][0]
        before = port.get("targetPort", port.get("port"))
        port["targetPort"] = _shift(before)
        site.save()
        return Mutation(
            context.relative(site.path),
            site.name,
            _change("targetPort", before, port["targetPort"]),
        )
    return None


def wrong_selector(context: MutationContext) -> Mutation | None:
    """M02: make the selector of a Service match no pod."""
    for site in _service_sites(context):
        selector = site.content["spec"]["selector"]
        key = sorted(selector)[0]
        before = selector[key]
        selector[key] = f"{before}{NAME_SUFFIX}"
        site.save()
        return Mutation(
            context.relative(site.path),
            site.name,
            _change(f"selector.{key}", before, selector[key]),
        )
    return None


def wrong_container_port(context: MutationContext) -> Mutation | None:
    """M03: declare a container port the application does not listen on."""
    sites = _ordered_by_name(list(manifest_sites(context)), context)
    for site in sites:
        for container in pod_containers(site):
            ports = container.get("ports") or []
            if ports and isinstance(ports[0].get("containerPort"), int):
                before = ports[0]["containerPort"]
                ports[0]["containerPort"] = _shift_port(before)
                site.save()
                return Mutation(
                    context.relative(site.path),
                    f"{site.name}/{container.get('name', '')}",
                    _change("containerPort", before, ports[0]["containerPort"]),
                )
    return None


def wrong_compose_port(context: MutationContext) -> Mutation | None:
    """M04: map a published Compose port to a wrong container port."""
    site = compose_site(context)
    if site is None:
        return None
    for name in compose_services(context, site):
        ports = (site.services[name] or {}).get("ports") or []
        for index, entry in enumerate(ports):
            parts = _port_parts(entry) if not isinstance(entry, dict) else None
            if parts is None or not parts[0]:
                continue
            ports[index] = f"{parts[0]}:{_shift_port(parts[1])}"
            site.save()
            return Mutation(
                context.relative(site.path),
                f"services.{name}",
                _change("ports", entry, ports[index]),
            )
    return None


def _environment_items(environment: Any) -> list[tuple[Any, str, str]]:
    """Get (key, name, value) of a dict or list environment."""
    if isinstance(environment, dict):
        return [(key, str(key), str(value)) for key, value in environment.items()]
    items = []
    for index, entry in enumerate(environment or []):
        name, _, value = str(entry).partition("=")
        items.append((index, name, value))
    return items


def _replace_host(value: str, hosts: list[str]) -> str | None:
    for host in hosts:
        pattern = re.compile(rf"(?<![\w.-]){re.escape(host)}(?![\w-])")
        if pattern.search(value):
            return pattern.sub(f"{host}{NAME_SUFFIX}", value, count=1)
    return None


def wrong_connection_env_compose(context: MutationContext) -> Mutation | None:
    """M05: point a connection setting of a Compose service to a wrong host."""
    site = compose_site(context)
    if site is None:
        return None
    hosts = sorted(site.services, key=len, reverse=True)
    for name in compose_services(context, site):
        service = site.services[name] or {}
        environment = service.get("environment")
        for key, variable, value in _environment_items(environment):
            replaced = _replace_host(value, [host for host in hosts if host != name])
            if replaced is None:
                continue
            environment[key] = (
                replaced if isinstance(environment, dict) else f"{variable}={replaced}"
            )
            site.save()
            return Mutation(
                context.relative(site.path),
                f"services.{name}.environment.{variable}",
                _change(variable, value, replaced),
            )
    return None


def wrong_connection_env_k8s(context: MutationContext) -> Mutation | None:
    """M05: point a connection setting of a container to a wrong host."""
    hosts = sorted(
        {
            (site.content.get("metadata") or {}).get("name", "")
            for site in manifest_sites(context, "Service")
        }
        - {""},
        key=len,
        reverse=True,
    )
    for site in _ordered_by_name(list(manifest_sites(context)), context):
        for container in pod_containers(site, init=True):
            for variable in container.get("env") or []:
                value = variable.get("value")
                if not isinstance(value, str):
                    continue
                replaced = _replace_host(value, hosts)
                if replaced is None:
                    continue
                variable["value"] = replaced
                site.save()
                return Mutation(
                    context.relative(site.path),
                    f"{site.name}/{container.get('name', '')}/env/{variable.get('name', '')}",
                    _change(variable.get("name", ""), value, replaced),
                )
    return None


def duplicate_host_port(context: MutationContext) -> Mutation | None:
    """M06: publish the host port of one Compose service on another one."""
    site = compose_site(context)
    if site is None:
        return None
    names = compose_services(context, site)
    for name in names:
        for entry in (site.services[name] or {}).get("ports") or []:
            parts = _port_parts(entry) if not isinstance(entry, dict) else None
            if parts is None or not parts[0]:
                continue
            host_port = parts[0].rpartition(":")[2]
            other = (
                next(other for other in names if other != name)
                if len(names) > 1
                else None
            )
            if other is None:
                return None
            service = site.services[other] or {}
            site.services[other] = service
            added = f"{host_port}:{parts[1]}"
            service["ports"] = [*(service.get("ports") or []), added]
            site.save()
            return Mutation(
                context.relative(site.path),
                f"services.{other}",
                f"ports: + {added} (host port of services.{name})",
            )
    return None


def _set_image_tag(image: str, tag: str) -> str:
    return f"{parse_image_reference(image).name}:{tag}"


def _mutate_k8s_image(
    context: MutationContext, tag: str, field_name: str
) -> Mutation | None:
    built = _built_images(context)
    for site in _ordered_by_name(list(manifest_sites(context)), context):
        for container in pod_containers(site):
            image = str(container.get("image", ""))
            if image and _pinned_external(image, built):
                container["image"] = _set_image_tag(image, tag)
                site.save()
                return Mutation(
                    context.relative(site.path),
                    f"{site.name}/{container.get('name', '')}",
                    _change(field_name, image, container["image"]),
                )
    return None


def _mutate_compose_image(
    context: MutationContext, tag: str, field_name: str
) -> Mutation | None:
    site = compose_site(context)
    if site is None:
        return None
    built = _built_images(context)
    for name in compose_services(context, site):
        service = site.services[name] or {}
        image = str(service.get("image", ""))
        if image and "build" not in service and _pinned_external(image, built):
            service["image"] = _set_image_tag(image, tag)
            site.save()
            return Mutation(
                context.relative(site.path),
                f"services.{name}",
                _change(field_name, image, service["image"]),
            )
    return None


def latest_tag_k8s(context: MutationContext) -> Mutation | None:
    """M07: replace a pinned image tag with latest."""
    return _mutate_k8s_image(context, LATEST_TAG, "image")


def latest_tag_compose(context: MutationContext) -> Mutation | None:
    """M07: replace a pinned image tag with latest."""
    return _mutate_compose_image(context, LATEST_TAG, "image")


def missing_tag_k8s(context: MutationContext) -> Mutation | None:
    """M08: reference an image tag that does not exist."""
    return _mutate_k8s_image(context, MISSING_TAG, "image")


def missing_tag_compose(context: MutationContext) -> Mutation | None:
    """M08: reference an image tag that does not exist."""
    return _mutate_compose_image(context, MISSING_TAG, "image")


def missing_dependency(context: MutationContext) -> Mutation | None:
    """M09: make a Compose service depend on a service that does not exist."""
    site = compose_site(context)
    if site is None:
        return None
    names = compose_services(context, site)
    if not names:
        return None
    service = site.services[names[0]] or {}
    site.services[names[0]] = service
    depends_on = service.get("depends_on")
    if isinstance(depends_on, dict):
        depends_on[MISSING_SERVICE] = {"condition": "service_started"}
    else:
        service["depends_on"] = [*(depends_on or []), MISSING_SERVICE]
    site.save()
    return Mutation(
        context.relative(site.path),
        f"services.{names[0]}",
        f"depends_on: + {MISSING_SERVICE}",
    )


def _dockerfiles(context: MutationContext) -> list[str]:
    """Get the Dockerfiles to mutate, the ones the runtime layer builds first."""
    built = sources.built_dockerfiles(context.config, context.repo_dir)
    return [*built, *(path for path in context.config.dockerfiles if path not in built)]


def _final_stage_start(lines: list[str]) -> int | None:
    starts = [index for index, line in enumerate(lines) if FROM_LINE.match(line)]
    return starts[-1] if starts else None


def _stage_names(lines: list[str]) -> set[str]:
    names = set()
    for line in lines:
        match = FROM_LINE.match(line)
        if match:
            parts = match.group(4).split()
            if len(parts) >= 2 and parts[0].upper() == "AS":
                names.add(parts[1].lower())
    return names


def _read_lines(context: MutationContext, dockerfile: str) -> tuple[Path, list[str]]:
    path = context.repo_dir / dockerfile
    return path, path.read_text(encoding="utf-8").splitlines()


def _write_lines(path: Path, lines: list[str]) -> None:
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def untagged_base_image(context: MutationContext) -> Mutation | None:
    """M10: remove the tag of an external base image."""
    for dockerfile in _dockerfiles(context):
        path, lines = _read_lines(context, dockerfile)
        stages = _stage_names(lines)
        for index in reversed(range(len(lines))):
            match = FROM_LINE.match(lines[index])
            if not match:
                continue
            image = match.group(3)
            reference = parse_image_reference(image)
            if (
                "$" in image
                or image.lower() in stages
                or not (reference.tag or reference.digest)
            ):
                continue
            untagged = reference.name
            lines[index] = f"{match.group(1)}{match.group(2)}{untagged}{match.group(4)}"
            _write_lines(path, lines)
            return Mutation(
                dockerfile, f"line {index + 1}", _change("FROM", image, untagged)
            )
    return None


def wrong_probe_port(context: MutationContext) -> Mutation | None:
    """M11: point a container probe to a port the application does not serve."""
    for site in _ordered_by_name(list(manifest_sites(context)), context):
        for container in pod_containers(site):
            for probe_key in PROBE_KEYS:
                probe = container.get(probe_key) or {}
                for handler in PROBE_HANDLERS:
                    if "port" not in (probe.get(handler) or {}):
                        continue
                    before = probe[handler]["port"]
                    probe[handler]["port"] = _shift(before)
                    site.save()
                    return Mutation(
                        context.relative(site.path),
                        f"{site.name}/{container.get('name', '')}/{probe_key}",
                        _change(f"{handler}.port", before, probe[handler]["port"]),
                    )
    return None


def failing_healthcheck(context: MutationContext) -> Mutation | None:
    """M12: make the health check of a Compose service always fail."""
    site = compose_site(context)
    if site is None:
        return None
    for name in compose_services(context, site):
        healthcheck = (site.services[name] or {}).get("healthcheck") or {}
        if "test" in healthcheck:
            before = healthcheck["test"]
            healthcheck["test"] = list(FAILING_HEALTHCHECK)
            site.save()
            return Mutation(
                context.relative(site.path),
                f"services.{name}.healthcheck",
                _change("test", before, FAILING_HEALTHCHECK),
            )
    return None


def missing_service(context: MutationContext) -> Mutation | None:
    """M13: delete a Service other workloads connect to."""
    targets = [connection.target for connection in context.config.connections]
    for target in dict.fromkeys(targets):
        for site in manifest_sites(context, "Service"):
            if (site.content.get("metadata") or {}).get("name") == target:
                name = site.name
                del site.documents[site.index]
                site.save()
                return Mutation(context.relative(site.path), name, "Service deleted")
    return None


def _healthy_targets(site: ComposeSite, names: list[str]) -> list[str]:
    targets = []
    for name in names:
        depends_on = (site.services[name] or {}).get("depends_on")
        if isinstance(depends_on, dict):
            targets += [
                target
                for target, condition in depends_on.items()
                if (condition or {}).get("condition") == "service_healthy"
            ]
    return list(dict.fromkeys(targets))


def missing_healthcheck(context: MutationContext) -> Mutation | None:
    """M14: delete the health check a service_healthy dependency waits for."""
    site = compose_site(context)
    if site is None:
        return None
    for target in _healthy_targets(site, compose_services(context, site)):
        service = site.services.get(target) or {}
        if "healthcheck" in service:
            del service["healthcheck"]
            site.save()
            return Mutation(
                context.relative(site.path), f"services.{target}", "healthcheck deleted"
            )
    return None


def root_user(context: MutationContext) -> Mutation | None:
    """M15: delete the non-root USER of the final stage."""
    for dockerfile in _dockerfiles(context):
        path, lines = _read_lines(context, dockerfile)
        start = _final_stage_start(lines)
        if start is None:
            continue
        users = [
            index
            for index in range(start, len(lines))
            if (match := USER_LINE.match(lines[index]))
            and match.group(1).lower() not in ROOT_USERS
        ]
        if not users:
            continue
        before = lines[users[-1]].strip()
        del lines[users[-1]]
        _write_lines(path, lines)
        return Mutation(dockerfile, f"line {users[-1] + 1}", f"{before} deleted")
    return None


def privileged_k8s(context: MutationContext) -> Mutation | None:
    """M16: run a container privileged (no rule covers it)."""
    for site in _ordered_by_name(list(manifest_sites(context)), context):
        for container in pod_containers(site):
            security = container.setdefault("securityContext", {}) or {}
            container["securityContext"] = security
            security["privileged"] = True
            site.save()
            return Mutation(
                context.relative(site.path),
                f"{site.name}/{container.get('name', '')}",
                "securityContext.privileged: true",
            )
    return None


def privileged_compose(context: MutationContext) -> Mutation | None:
    """M16: run a Compose service privileged (no rule covers it)."""
    site = compose_site(context)
    if site is None:
        return None
    names = compose_services(context, site)
    if not names:
        return None
    service = site.services[names[0]] or {}
    site.services[names[0]] = service
    service["privileged"] = True
    site.save()
    return Mutation(
        context.relative(site.path), f"services.{names[0]}", "privileged: true"
    )


def invalid_field_type(context: MutationContext) -> Mutation | None:
    """M17: give a manifest field a value of the wrong type."""
    for site in _ordered_by_name(list(manifest_sites(context, "Deployment")), context):
        spec = site.content.setdefault("spec", {})
        before = spec.get("replicas", 1)
        spec["replicas"] = INVALID_REPLICAS
        site.save()
        return Mutation(
            context.relative(site.path),
            site.name,
            _change("replicas", before, INVALID_REPLICAS),
        )
    return None


def _break_indentation(path: Path, context: MutationContext) -> Mutation | None:
    lines = path.read_text(encoding="utf-8").splitlines()
    keys = [index for index, line in enumerate(lines) if TOP_LEVEL_KEY.match(line)]
    for index in keys[1:]:
        broken = [*lines[:index], f" {lines[index]}", *lines[index + 1 :]]
        try:
            list(yaml.safe_load_all("\n".join(broken)))
        except yaml.YAMLError:
            _write_lines(path, broken)
            return Mutation(
                context.relative(path),
                f"line {index + 1}",
                f"'{lines[index].strip()}' indented by one space",
            )
    return None


def broken_yaml_compose(context: MutationContext) -> Mutation | None:
    """M18: break the indentation of the Compose file."""
    path = sources.compose_file(context.config, context.repo_dir)
    if path is None or not path.is_file():
        return None
    return _break_indentation(path, context)


def broken_yaml_k8s(context: MutationContext) -> Mutation | None:
    """M18: break the indentation of a manifest file."""
    sites = _ordered_by_name(list(manifest_sites(context, "Deployment")), context)
    for site in sites:
        mutation = _break_indentation(site.path, context)
        if mutation is not None:
            return mutation
    return None


def invalid_instruction(context: MutationContext) -> Mutation | None:
    """M19: add an unknown instruction to the final stage of a Dockerfile."""
    for dockerfile in _dockerfiles(context):
        path, lines = _read_lines(context, dockerfile)
        start = _final_stage_start(lines)
        if start is None:
            continue
        lines.insert(start + 1, INVALID_INSTRUCTION)
        _write_lines(path, lines)
        return Mutation(dockerfile, f"line {start + 2}", f"+ {INVALID_INSTRUCTION}")
    return None
