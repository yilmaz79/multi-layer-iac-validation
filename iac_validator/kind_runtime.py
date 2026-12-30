"""Runtime layer on Kubernetes: deploys the manifests of the target into a
temporary kind cluster and checks its workloads, Services and connections with
ephemeral probe containers."""

import copy
import itertools
import os
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import yaml
from loguru import logger

from iac_validator.config import (
    ConnectionExpectation,
    RuntimeSettings,
    ServiceExpectation,
)
from iac_validator.helpers import (
    ROLLOUT_KINDS,
    DockerImageHelper,
    KindHelper,
    KubectlHelper,
)
from iac_validator.image_builds import find_replacement
from iac_validator.images import parse_image_reference
from iac_validator.kubernetes import (
    DEFAULT_NAMESPACE,
    KubernetesModel,
    ManifestDocument,
    Service,
    Workload,
    pod_template,
)
from iac_validator.runtime_checks import http_command, parse_http_status, port_command
from iac_validator.structural_checks import Finding, Severity

CLUSTER_NAME_PREFIX = "iacval"
# kind adds suffixes such as -control-plane to the cluster name
MAX_TARGET_NAME_LENGTH = 25
PROBE_POD_NAME = "iacval-probe"
PROBE_POD = (DEFAULT_NAMESPACE, PROBE_POD_NAME)
PROBE_CONTAINER_PREFIX = "iacval-probe"
# Time an ephemeral probe container gets to start and finish
PROBE_WAIT_IN_SEC = 60
POLL_INTERVAL_IN_SEC = 1
IF_NOT_PRESENT = "IfNotPresent"
WAITABLE_KINDS = ROLLOUT_KINDS | {"Job"}
DIGEST_LENGTH = 12
# Log lines of a failing container added to the RK-01 finding
LOG_TAIL_LINES = 5
HELM_HOOK_ANNOTATION = "helm.sh/hook"
HELM_TEST_HOOK = "test"
# Host name the job reaches the Docker daemon by, e.g. the docker:dind service
# in GitLab CI; the API server of the cluster is then served on that host
API_HOST_VARIABLE = "IACVAL_KIND_API_HOST"
ALL_INTERFACES = "0.0.0.0"
MILLICORES_PER_CORE = 1000
MILLICORE_SUFFIX = "m"


def cluster_name(target_name: str) -> str:
    """Get a unique cluster name for a target."""
    return (
        f"{CLUSTER_NAME_PREFIX}-{target_name[:MAX_TARGET_NAME_LENGTH]}"
        f"-{uuid.uuid4().hex[:6]}"
    )


def local_reference(reference: str) -> str:
    """Get the reference an image is loaded into the cluster with; an image
    referenced by digest gets a tag, because a loaded archive keeps only
    tagged names."""
    image = parse_image_reference(reference)
    if not image.digest:
        return reference
    digest = image.digest.partition(":")[2][:DIGEST_LENGTH]
    tag = f"{image.tag}-{digest}" if image.tag else digest
    return f"{CLUSTER_NAME_PREFIX}-local/{image.name.rsplit('/', 1)[-1]}:{tag}"


def _pod_containers(content: dict[str, Any]) -> list[dict[str, Any]]:
    """Get the init and app containers of a resource with a pod template."""
    template = pod_template(content.get("kind", ""), content)
    if template is None:
        return []
    spec = template.get("spec") or {}
    return [*(spec.get("initContainers") or []), *(spec.get("containers") or [])]


def collect_images(documents: list[ManifestDocument]) -> list[str]:
    """Get the images the containers of the manifests use."""
    return sorted(
        {
            container["image"]
            for document in documents
            for container in _pod_containers(document.content)
            if container.get("image")
        }
    )


def rewrite_images(
    documents: list[ManifestDocument], replacements: dict[str, str]
) -> list[ManifestDocument]:
    """Get copies of the documents whose container images are replaced and
    taken from the node instead of being pulled."""
    rewritten = []
    for document in documents:
        content = copy.deepcopy(document.content)
        for container in _pod_containers(content):
            replacement = find_replacement(container.get("image", ""), replacements)
            if replacement:
                container["image"] = replacement
                container["imagePullPolicy"] = IF_NOT_PRESENT
        rewritten.append(ManifestDocument(source=document.source, content=content))
    return rewritten


def parse_cpu_millicores(quantity: Any) -> int | None:
    """Get the millicores of a Kubernetes CPU quantity such as 250m, 0.5 or 2,
    or None if the quantity cannot be read."""
    text = str(quantity).strip()
    try:
        if text.endswith(MILLICORE_SUFFIX):
            return int(float(text[: -len(MILLICORE_SUFFIX)]))
        return int(float(text) * MILLICORES_PER_CORE)
    except ValueError:
        return None


def _scaled_cpu(quantity: Any, scale: float) -> str | None:
    """Get the CPU quantity multiplied by the scale, at least 1m."""
    millicores = parse_cpu_millicores(quantity)
    if millicores is None:
        return None
    return f"{max(1, round(millicores * scale))}{MILLICORE_SUFFIX}"


def scale_cpu_requests(
    documents: list[ManifestDocument], scale: float
) -> list[ManifestDocument]:
    """Get copies of the documents whose container CPU requests are multiplied
    by the scale. A container with only a CPU limit gets a scaled request,
    because Kubernetes otherwise requests the limit. Limits stay unchanged."""
    if scale == 1:
        return documents
    scaled = []
    for document in documents:
        content = copy.deepcopy(document.content)
        for container in _pod_containers(content):
            resources = container.get("resources") or {}
            requests = resources.get("requests") or {}
            limits = resources.get("limits") or {}
            quantity = requests.get("cpu", limits.get("cpu"))
            if quantity is None:
                continue
            value = _scaled_cpu(quantity, scale)
            if value is None:
                logger.warning(
                    f"The CPU quantity {quantity} of container "
                    f"{container.get('name', '')} cannot be read; it is not scaled."
                )
                continue
            container["resources"] = {
                **resources,
                "requests": {**requests, "cpu": value},
            }
        scaled.append(ManifestDocument(source=document.source, content=content))
    return scaled


def is_helm_test_hook(document: ManifestDocument) -> bool:
    """Tell whether a document is a Helm test hook, which helm install does
    not create and only helm test runs."""
    annotations = (document.content.get("metadata") or {}).get("annotations") or {}
    hooks = str(annotations.get(HELM_HOOK_ANNOTATION, ""))
    return HELM_TEST_HOOK in (hook.strip() for hook in hooks.split(","))


def namespace_documents(documents: list[ManifestDocument]) -> list[dict[str, Any]]:
    """Get the Namespace resources the manifests use but do not define."""
    defined = {
        (document.content.get("metadata") or {}).get("name")
        for document in documents
        if document.content.get("kind") == "Namespace"
    }
    used = {
        (document.content.get("metadata") or {}).get("namespace")
        for document in documents
    }
    return [
        {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": namespace}}
        for namespace in sorted(used - defined - {None, "", DEFAULT_NAMESPACE})
    ]


def probe_pod(image: str) -> dict[str, Any]:
    """Get the idle pod ephemeral probe containers are attached to when a
    check is not run from a workload pod."""
    return {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {"name": PROBE_POD_NAME, "namespace": DEFAULT_NAMESPACE},
        "spec": {
            "terminationGracePeriodSeconds": 0,
            "containers": [
                {
                    "name": "idle",
                    "image": image,
                    "imagePullPolicy": IF_NOT_PRESENT,
                    "command": ["sleep", "86400"],
                }
            ],
        },
    }


def ephemeral_exit_code(pod: dict[str, Any], container: str) -> int | None:
    """Get the exit code of a finished ephemeral container of a pod, or None
    while it runs."""
    for status in (pod.get("status") or {}).get("ephemeralContainerStatuses") or []:
        if status.get("name") == container:
            terminated = (status.get("state") or {}).get("terminated")
            return int(terminated["exitCode"]) if terminated else None
    return None


def container_problem(container: dict[str, Any]) -> str:
    """Get why a container waits, terminated with an error or runs without
    being ready, such as ImagePullBackOff, with its restarts and the reason
    of its last termination, e.g. OOMKilled; empty when it has no problem."""
    state = container.get("state") or {}
    waiting = state.get("waiting") or {}
    terminated = state.get("terminated") or {}
    reason = waiting.get("reason") or (
        terminated.get("reason") if terminated.get("exitCode") else ""
    )
    if not reason and "running" in state and not container.get("ready", True):
        reason = "running but not ready"
    if not reason:
        return ""
    restarts = int(container.get("restartCount") or 0)
    last = ((container.get("lastState") or {}).get("terminated") or {}).get("reason")
    details = [
        *([f"restarts: {restarts}"] if restarts else []),
        *([f"last terminated: {last}"] if last else []),
    ]
    return f"{reason} ({', '.join(details)})" if details else reason


def first_problem_container(
    pods: list[dict[str, Any]],
) -> tuple[tuple[str, str], str, bool] | None:
    """Get the pod (namespace, name), the name and whether it restarted of
    the first container that has a problem, or None."""
    for pod in pods:
        metadata = pod.get("metadata") or {}
        status = pod.get("status") or {}
        for container in [
            *(status.get("initContainerStatuses") or []),
            *(status.get("containerStatuses") or []),
        ]:
            if container_problem(container):
                return (
                    (metadata.get("namespace", DEFAULT_NAMESPACE), metadata["name"]),
                    container.get("name", ""),
                    int(container.get("restartCount") or 0) > 0,
                )
    return None


def scheduling_problem(pod: dict[str, Any]) -> str:
    """Get why the scheduler cannot place a pod, such as insufficient memory
    on the nodes, or an empty string."""
    for condition in (pod.get("status") or {}).get("conditions") or []:
        if (
            condition.get("type") == "PodScheduled"
            and condition.get("status") == "False"
        ):
            return f"{condition.get('reason', 'Unschedulable')}: {condition.get('message', '')}"
    return ""


def pod_problems(pods: list[dict[str, Any]]) -> list[str]:
    """Get the scheduling problems of the pods and the problems of their
    containers."""
    problems = []
    for pod in pods:
        status = pod.get("status") or {}
        scheduling = scheduling_problem(pod)
        if scheduling:
            problems.append(f"{pod['metadata']['name']}: {scheduling}")
        for container in [
            *(status.get("initContainerStatuses") or []),
            *(status.get("containerStatuses") or []),
        ]:
            problem = container_problem(container)
            if problem:
                problems.append(
                    f"{pod['metadata']['name']}/{container.get('name', '')}: {problem}"
                )
    return problems


def cluster_config(api_host: str) -> str:
    """Get the kind configuration that serves the API server on every
    interface of the Docker host and adds api_host to its certificate, or an
    empty string when no api_host is given."""
    if not api_host:
        return ""
    config = {
        "kind": "Cluster",
        "apiVersion": "kind.x-k8s.io/v1alpha4",
        "networking": {"apiServerAddress": ALL_INTERFACES},
        "kubeadmConfigPatches": [
            yaml.safe_dump(
                {
                    "kind": "ClusterConfiguration",
                    "apiServer": {"certSANs": [api_host]},
                }
            )
        ],
    }
    return yaml.safe_dump(config, sort_keys=False)


def point_kubeconfig(kubeconfig: Path, api_host: str) -> bool:
    """Replace the host of every cluster server in the kubeconfig file with
    api_host and keep the port."""
    try:
        content = yaml.safe_load(kubeconfig.read_text(encoding="utf-8")) or {}
        for cluster in content.get("clusters") or []:
            server = urlsplit(cluster["cluster"]["server"])
            netloc = f"{api_host}:{server.port}" if server.port else api_host
            cluster["cluster"]["server"] = urlunsplit(server._replace(netloc=netloc))
        kubeconfig.write_text(
            yaml.safe_dump(content, sort_keys=False), encoding="utf-8"
        )
    except (OSError, yaml.YAMLError, KeyError, TypeError, ValueError) as exc:
        logger.error(f"Pointing {kubeconfig} to {api_host} failed. Cause: {exc}")
        return False
    logger.info(f"Pointed {kubeconfig} to the API server host {api_host}.")
    return True


@dataclass
class KindEnvironment:
    """Temporary kind cluster the manifests of a target are deployed into."""

    name: str
    work_dir: Path
    runtime: RuntimeSettings
    probe_image: str = ""
    probe_counter: itertools.count = field(default_factory=itertools.count)

    @property
    def kubeconfig(self) -> Path:
        """Kubeconfig file of the cluster, kept apart from the kubeconfig of
        the user."""
        return self.work_dir / f"{self.name}.kubeconfig"

    @property
    def archive(self) -> Path:
        """Temporary archive of the images loaded into the cluster."""
        return self.work_dir / f"{self.name}-images.tar"

    def create(self) -> bool:
        """Create the cluster."""
        self.work_dir.mkdir(parents=True, exist_ok=True)
        api_host = os.environ.get(API_HOST_VARIABLE, "")
        if not KindHelper.create_cluster(
            self.name,
            self.runtime.kubernetes.node_image,
            self.kubeconfig,
            self.runtime.wait_timeout_in_sec,
            cluster_config(api_host),
        ):
            return False
        return not api_host or point_kubeconfig(self.kubeconfig, api_host)

    def delete(self) -> bool:
        """Delete the cluster and its kubeconfig file."""
        success = KindHelper.delete_cluster(self.name, self.kubeconfig)
        return _remove(self.kubeconfig) and success

    def load_images(self, images: list[str]) -> tuple[dict[str, str], bool]:
        """Load the images that are available locally into the cluster and get
        the references they are loaded with; the nodes pull the others."""
        replacements = {}
        for image in images:
            if not DockerImageHelper.exists(image):
                logger.info(f"Image {image} is not available locally, it is pulled.")
                continue
            reference = local_reference(image)
            if reference != image and not DockerImageHelper.tag(image, reference):
                return {}, False
            replacements[image] = reference
        if not replacements:
            return replacements, True
        platform, success = DockerImageHelper.get_platform()
        success = (
            success
            and DockerImageHelper.save(
                sorted(set(replacements.values())), self.archive, platform
            )
            and KindHelper.load_image_archive(self.name, self.archive)
        )
        _remove(self.archive)
        return replacements, success

    def deploy(
        self, documents: list[ManifestDocument], built_images: dict[str, str]
    ) -> tuple[list[ManifestDocument], bool]:
        """Replace the references of the images built from the repository,
        scale the CPU requests, load the images, apply the manifests with the
        probe pod and get the deployed manifest documents."""
        documents = scale_cpu_requests(
            rewrite_images(
                [d for d in documents if not is_helm_test_hook(d)], built_images
            ),
            self.runtime.kubernetes.cpu_request_scale,
        )
        loaded, success = self.load_images(
            [*collect_images(documents), self.runtime.probe_image]
        )
        if not success:
            return [], False
        documents = rewrite_images(documents, loaded)
        self.probe_image = loaded.get(
            self.runtime.probe_image, self.runtime.probe_image
        )
        contents = [
            *namespace_documents(documents),
            *(document.content for document in documents),
            probe_pod(self.probe_image),
        ]
        if not KubectlHelper.apply(
            self.kubeconfig, yaml.safe_dump_all(contents, sort_keys=False)
        ):
            return [], False
        message, ready, success = KubectlHelper.wait_for_workload(
            self.kubeconfig,
            "Pod",
            PROBE_POD_NAME,
            DEFAULT_NAMESPACE,
            self.runtime.wait_timeout_in_sec,
        )
        if not success or not ready:
            logger.error(f"Starting the probe pod failed. Cause: {message}")
            return [], False
        return documents, True

    def get_log_tail(self, pods: list[dict[str, Any]]) -> str:
        """Get the last log lines of the first container of the pods that has
        a problem, from its crashed instance when it restarted, joined into
        one line; empty when there is none or the logs cannot be read."""
        problem = first_problem_container(pods)
        if problem is None:
            return ""
        pod, container, restarted = problem
        output, success = KubectlHelper.logs(
            self.kubeconfig, pod, container, previous=restarted, tail=LOG_TAIL_LINES
        )
        if not success:
            return ""
        return " | ".join(line.strip() for line in output.splitlines() if line.strip())

    def get_pods(self, workload: Workload) -> tuple[list[dict[str, Any]], bool]:
        """Get the pods of a workload by its pod labels."""
        selector = ",".join(
            f"{key}={value}" for key, value in workload.pod_labels.items()
        )
        data, success = KubectlHelper.get_json(
            self.kubeconfig,
            ["pods", "--namespace", workload.namespace, "--selector", selector],
        )
        if not success or data is None:
            return [], False
        return data.get("items") or [], True

    def run_probe(
        self, pod: tuple[str, str], command: list[str]
    ) -> tuple[str, int | None, bool]:
        """Run a command in an ephemeral probe container in the network of a
        pod (namespace, name) and get its output, exit code and whether the
        probe could be run."""
        container = f"{PROBE_CONTAINER_PREFIX}-{next(self.probe_counter)}"
        if not KubectlHelper.debug(
            self.kubeconfig, pod, (container, self.probe_image), command
        ):
            return "", None, False
        deadline = time.monotonic() + PROBE_WAIT_IN_SEC
        while time.monotonic() < deadline:
            data, success = KubectlHelper.get_json(
                self.kubeconfig, ["pod", pod[1], "--namespace", pod[0]]
            )
            if not success or data is None:
                return "", None, False
            exit_code = ephemeral_exit_code(data, container)
            if exit_code is not None:
                output, success = KubectlHelper.logs(self.kubeconfig, pod, container)
                return output, exit_code, success
            time.sleep(POLL_INTERVAL_IN_SEC)
        logger.error(
            f"Running the probe {container} in {pod[1]} failed. Cause: it did not "
            f"finish in {PROBE_WAIT_IN_SEC} s."
        )
        return "", None, False


def _remove(path: Path) -> bool:
    """Remove a file when it exists."""
    try:
        path.unlink(missing_ok=True)
        return True
    except OSError as ex:
        logger.error(f"Removing {path} failed. Cause: {repr(ex)}")
        return False


def check_workloads(
    environment: KindEnvironment, model: KubernetesModel
) -> tuple[list[Finding], bool]:
    """Wait for the workloads and get those that are not rolled out, or Jobs
    that are not complete, as findings."""
    findings = []
    for workload in model.workloads:
        if workload.kind not in WAITABLE_KINDS:
            logger.info(f"{workload.kind} {workload.name} is not waited for.")
            continue
        message, ready, success = KubectlHelper.wait_for_workload(
            environment.kubeconfig,
            workload.kind,
            workload.name,
            workload.namespace,
            environment.runtime.wait_timeout_in_sec,
        )
        if not success:
            return [], False
        if ready:
            continue
        pods, success = environment.get_pods(workload)
        problems = "; ".join(pod_problems(pods)) if success else ""
        log_tail = environment.get_log_tail(pods) if success else ""
        findings.append(
            Finding(
                rule_id="RK-01",
                severity=Severity.ERROR,
                file=workload.source,
                message=(
                    f"{workload.kind} {workload.name} is not ready: {message}"
                    f"{f' ({problems})' if problems else ''}"
                    f"{f' Last log lines: {log_tail}' if log_tail else ''}"
                ),
            )
        )
    return findings, True


def _ready_endpoints(slices: dict[str, Any]) -> int:
    """Count the ready endpoints of the EndpointSlices of a Service."""
    return sum(
        1
        for endpoint_slice in slices.get("items") or []
        for endpoint in endpoint_slice.get("endpoints") or []
        if (endpoint.get("conditions") or {}).get("ready")
    )


def check_service_endpoints(
    environment: KindEnvironment, model: KubernetesModel
) -> tuple[list[Finding], bool]:
    """Get the Services with a selector that have no ready endpoint as
    findings."""
    findings = []
    for service in (service for service in model.services if service.selector):
        slices, success = KubectlHelper.get_json(
            environment.kubeconfig,
            [
                "endpointslices",
                "--namespace",
                service.namespace,
                "--selector",
                f"kubernetes.io/service-name={service.name}",
            ],
        )
        if not success or slices is None:
            return [], False
        if not _ready_endpoints(slices):
            findings.append(
                Finding(
                    rule_id="RK-02",
                    severity=Severity.ERROR,
                    file=service.source,
                    message=f"Service {service.name} has no ready endpoint.",
                )
            )
    return findings, True


def _forwards_to(
    model: KubernetesModel, service: Service, target_port: int | str, port: int
) -> bool:
    """Tell whether a Service target port is the container port, directly or
    through a named container port of the selected workloads."""
    if isinstance(target_port, int) or str(target_port).isdigit():
        return int(target_port) == port
    return any(
        container_port.name == target_port and container_port.port == port
        for workload in model.selected_workloads(service)
        for container in workload.app_containers
        for container_port in container.ports
    )


def service_port(model: KubernetesModel, service: Service, port: int) -> int | None:
    """Get the Service port that forwards to a container port."""
    return next(
        (
            service_port.port
            for service_port in service.ports
            if _forwards_to(model, service, service_port.target_port, port)
        ),
        None,
    )


def _service_finding(rule_id: str, source: str, message: str) -> list[Finding]:
    """Get an error finding of a Service check."""
    return [
        Finding(rule_id=rule_id, severity=Severity.ERROR, file=source, message=message)
    ]


def _resolve_service(
    model: KubernetesModel, expectation: ServiceExpectation
) -> tuple[Service | None, int, list[Finding]]:
    """Get the expected Service and its port that forwards to the expected
    container port, or a finding when there is none."""
    service = model.get_service(expectation.name)
    if service is None:
        return (
            None,
            0,
            _service_finding(
                "RK-03", expectation.name, f"No Service is named {expectation.name}."
            ),
        )
    port = service_port(model, service, expectation.port)
    if port is None:
        return (
            None,
            0,
            _service_finding(
                "RK-03",
                service.source,
                f"Service {service.name} does not forward to container port "
                f"{expectation.port}.",
            ),
        )
    return service, port, []


def _check_http(
    environment: KindEnvironment,
    service: Service,
    url: str,
    expectation: ServiceExpectation,
) -> tuple[list[Finding], bool]:
    """Get a finding when the HTTP endpoint of a Service does not return the
    expected status."""
    output, _, success = environment.run_probe(PROBE_POD, http_command(url))
    if not success:
        return [], False
    if (status := parse_http_status(output)) == expectation.http_status:
        return [], True
    return (
        _service_finding(
            "RK-04",
            service.source,
            f"GET {expectation.http_path} on Service {service.name} returned "
            f"{status or 'no response'}, expected {expectation.http_status}.",
        ),
        True,
    )


def check_service(
    environment: KindEnvironment,
    model: KubernetesModel,
    expectation: ServiceExpectation,
) -> tuple[list[Finding], bool]:
    """Get the findings of a Service that does not forward to the expected
    container port, whose port does not accept connections or whose HTTP
    endpoint does not return the expected status."""
    service, port, findings = _resolve_service(model, expectation)
    if service is None:
        return findings, True

    host = f"{service.name}.{service.namespace}.svc.cluster.local"
    _, exit_code, success = environment.run_probe(PROBE_POD, port_command(host, port))
    if not success:
        return [], False
    if exit_code != 0:
        return (
            _service_finding(
                "RK-03",
                service.source,
                f"Service {service.name} port {port} does not accept connections.",
            ),
            True,
        )
    if not expectation.http_path:
        return [], True
    return _check_http(
        environment,
        service,
        f"http://{host}:{port}{expectation.http_path}",
        expectation,
    )


def source_workloads(model: KubernetesModel, name: str) -> tuple[Workload, ...]:
    """Get the workloads named like the connection source, or else the
    workloads the Service of that name selects."""
    named = tuple(workload for workload in model.workloads if workload.name == name)
    if named:
        return named
    service = model.get_service(name)
    return model.selected_workloads(service) if service is not None else ()


def _running_pod(pods: list[dict[str, Any]]) -> str:
    """Get the name of the first running pod, or an empty string."""
    return next(
        (
            pod["metadata"]["name"]
            for pod in pods
            if (pod.get("status") or {}).get("phase") == "Running"
        ),
        "",
    )


def check_connection(
    environment: KindEnvironment,
    model: KubernetesModel,
    expectation: ConnectionExpectation,
) -> tuple[list[Finding], bool]:
    """Get a finding when a pod of the source workload cannot connect to the
    target Service port."""
    workloads = source_workloads(model, expectation.source)
    if not workloads:
        return (
            _service_finding(
                "RK-05",
                expectation.source,
                f"No workload runs the connection source {expectation.source}.",
            ),
            True,
        )
    workload = workloads[0]
    pods, success = environment.get_pods(workload)
    if not success:
        return [], False
    pod = _running_pod(pods)
    if not pod:
        return (
            _service_finding(
                "RK-05",
                workload.source,
                f"{workload.kind} {workload.name} has no running pod.",
            ),
            True,
        )
    _, exit_code, success = environment.run_probe(
        (workload.namespace, pod), port_command(expectation.target, expectation.port)
    )
    if not success:
        return [], False
    if exit_code == 0:
        return [], True
    return (
        _service_finding(
            "RK-05",
            workload.source,
            f"{workload.kind} {workload.name} cannot connect to "
            f"{expectation.target}:{expectation.port}.",
        ),
        True,
    )
