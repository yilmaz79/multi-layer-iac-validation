"""Catalog of the mutation operators with their Gang of Eight defect
category and the layers and rules expected to detect them."""

from evaluation.operators import (
    FileKind,
    Operator,
    broken_yaml_compose,
    broken_yaml_k8s,
    duplicate_host_port,
    failing_healthcheck,
    invalid_field_type,
    invalid_instruction,
    latest_tag_compose,
    latest_tag_k8s,
    missing_dependency,
    missing_healthcheck,
    missing_service,
    missing_tag_compose,
    missing_tag_k8s,
    privileged_compose,
    privileged_k8s,
    reserialize,
    root_user,
    untagged_base_image,
    wrong_compose_port,
    wrong_connection_env_compose,
    wrong_connection_env_k8s,
    wrong_container_port,
    wrong_probe_port,
    wrong_selector,
    wrong_target_port,
)

CONFIGURATION = "configuration data"
DEPENDENCY = "dependency"
SERVICE = "service"
SECURITY = "security"
SYNTAX = "syntax"
CONTROL = "control"

OPERATORS: tuple[Operator, ...] = (
    Operator(
        "M00",
        FileKind.YAML,
        CONTROL,
        "Re-serialize the edited YAML files",
        "not detected",
        reserialize,
    ),
    Operator(
        "M01",
        FileKind.KUBERNETES,
        CONFIGURATION,
        "Wrong Service targetPort",
        "K8-02; RK-03/RK-05",
        wrong_target_port,
    ),
    Operator(
        "M02",
        FileKind.KUBERNETES,
        CONFIGURATION,
        "Service selector matches no pod",
        "K8-01; RK-02",
        wrong_selector,
    ),
    Operator(
        "M03",
        FileKind.KUBERNETES,
        CONFIGURATION,
        "Wrong containerPort",
        "K8-02/X-01 (structural only)",
        wrong_container_port,
    ),
    Operator(
        "M04",
        FileKind.COMPOSE,
        CONFIGURATION,
        "Wrong container port in a port mapping",
        "X-01 (structural only)",
        wrong_compose_port,
    ),
    Operator(
        "M05",
        FileKind.COMPOSE,
        CONFIGURATION,
        "Wrong host in a connection setting",
        "RT-01/RT-04 (runtime only)",
        wrong_connection_env_compose,
    ),
    Operator(
        "M05",
        FileKind.KUBERNETES,
        CONFIGURATION,
        "Wrong host in a connection setting",
        "RK-01/RK-05 (runtime only)",
        wrong_connection_env_k8s,
    ),
    Operator(
        "M06",
        FileKind.COMPOSE,
        CONFIGURATION,
        "Host port published twice",
        "CO-02; RT-01",
        duplicate_host_port,
    ),
    Operator(
        "M07",
        FileKind.KUBERNETES,
        DEPENDENCY,
        "Image tag replaced with latest",
        "K8-04",
        latest_tag_k8s,
    ),
    Operator(
        "M07",
        FileKind.COMPOSE,
        DEPENDENCY,
        "Image tag replaced with latest",
        "CO-04",
        latest_tag_compose,
    ),
    Operator(
        "M08",
        FileKind.KUBERNETES,
        DEPENDENCY,
        "Image tag that does not exist",
        "RK-01 (runtime only)",
        missing_tag_k8s,
    ),
    Operator(
        "M08",
        FileKind.COMPOSE,
        DEPENDENCY,
        "Image tag that does not exist",
        "RT-01 (runtime only)",
        missing_tag_compose,
    ),
    Operator(
        "M09",
        FileKind.COMPOSE,
        DEPENDENCY,
        "depends_on a missing service",
        "compose config; CO-01",
        missing_dependency,
    ),
    Operator(
        "M10",
        FileKind.DOCKERFILE,
        DEPENDENCY,
        "Untagged base image",
        "DF-01; hadolint DL3006",
        untagged_base_image,
    ),
    Operator(
        "M11",
        FileKind.KUBERNETES,
        SERVICE,
        "Wrong probe port",
        "K8-03; RK-01",
        wrong_probe_port,
    ),
    Operator(
        "M12",
        FileKind.COMPOSE,
        SERVICE,
        "Health check always fails",
        "RT-01 (runtime only)",
        failing_healthcheck,
    ),
    Operator(
        "M13",
        FileKind.KUBERNETES,
        SERVICE,
        "Service of a connection target deleted",
        "X-02; RK-03/RK-05",
        missing_service,
    ),
    Operator(
        "M14",
        FileKind.COMPOSE,
        SERVICE,
        "Health check of a service_healthy dependency deleted",
        "CO-03; RT-01",
        missing_healthcheck,
    ),
    Operator(
        "M15",
        FileKind.DOCKERFILE,
        SECURITY,
        "Final stage runs as root",
        "DF-03",
        root_user,
    ),
    Operator(
        "M16",
        FileKind.KUBERNETES,
        SECURITY,
        "Privileged container",
        "not detected (no rule)",
        privileged_k8s,
    ),
    Operator(
        "M16",
        FileKind.COMPOSE,
        SECURITY,
        "Privileged service",
        "not detected (no rule)",
        privileged_compose,
    ),
    Operator(
        "M17",
        FileKind.KUBERNETES,
        SYNTAX,
        "Field with a wrong value type",
        "kubeconform; RK-01",
        invalid_field_type,
    ),
    Operator(
        "M18",
        FileKind.COMPOSE,
        SYNTAX,
        "Broken YAML indentation",
        "compose config; parse",
        broken_yaml_compose,
    ),
    Operator(
        "M18",
        FileKind.KUBERNETES,
        SYNTAX,
        "Broken YAML indentation",
        "kubeconform; parse",
        broken_yaml_k8s,
    ),
    Operator(
        "M19",
        FileKind.DOCKERFILE,
        SYNTAX,
        "Unknown Dockerfile instruction",
        "hadolint; parse; build",
        invalid_instruction,
    ),
)


def get_operators(codes: list[str] | None = None) -> list[Operator]:
    """Get the operators whose code or mutant id is given (default: all)."""
    if not codes:
        return list(OPERATORS)
    return [
        operator
        for operator in OPERATORS
        if operator.code in codes or operator.mutant_id in codes
    ]
