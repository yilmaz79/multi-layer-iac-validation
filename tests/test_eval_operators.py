import pytest
import yaml

from evaluation import catalog, operators, sources
from evaluation.operators import FileKind, MutationContext
from iac_validator.config import TargetConfig
from tests.eval_fixtures import TARGET, make_repo, write_yaml

EMPTY_TARGET = {"name": "empty", "dockerfiles": []}


@pytest.fixture(name="context")
def fixture_context(tmp_path):
    config, repo = make_repo(tmp_path)
    return MutationContext(config, repo)


@pytest.fixture(name="empty_context")
def fixture_empty_context(tmp_path):
    config, repo = make_repo(tmp_path / "empty", EMPTY_TARGET)
    return MutationContext(config, repo)


def _documents(context, path):
    return sources.load_documents(context.repo_dir / path)


def _compose(context):
    return _documents(context, "docker-compose.yml")[0]["services"]


def _container(context, path, index=0):
    return _documents(context, path)[index]["spec"]["template"]["spec"]["containers"][0]


# sources --------------------------------------------------------------------


def test_kubernetes_files_success(context):
    files = sources.kubernetes_files(context.config, context.repo_dir)

    assert [context.relative(path) for path in files] == [
        "k8s/db.yaml",
        "k8s/web.yaml",
        "kz/base/cache.yaml",
        "kz/overlay/extra.yaml",
    ]


def test_kubernetes_files_success_when_plain_file_and_cycle(tmp_path):
    target = {
        **TARGET,
        "kubernetes": {
            "sources": [
                {"type": "plain", "path": "k8s/web.yaml"},
                {"type": "kustomize", "path": "loop"},
            ]
        },
    }
    config, repo = make_repo(tmp_path, target)
    write_yaml(repo / "loop" / "kustomization.yaml", [{"resources": ["."]}])
    (repo / "empty").mkdir()
    (repo / "empty" / "kustomization.yaml").write_text("", encoding="utf-8")

    files = sources.kubernetes_files(config, repo)

    assert [path.name for path in files] == ["web.yaml"]
    assert not sources.kustomize_files(repo / "empty")
    assert not sources.kustomize_files(repo / "k8s")


def test_compose_file_success(context, empty_context):
    assert sources.compose_file(context.config, context.repo_dir).name == (
        "docker-compose.yml"
    )
    assert sources.compose_file(empty_context.config, empty_context.repo_dir) is None


def test_built_dockerfiles_success(context, empty_context):
    assert sources.built_dockerfiles(context.config, context.repo_dir) == [
        "app/Dockerfile"
    ]
    assert not sources.built_dockerfiles(empty_context.config, empty_context.repo_dir)


def test_built_dockerfiles_success_when_compose_file_missing(context):
    (context.repo_dir / "docker-compose.yml").unlink()

    assert sources.built_dockerfiles(context.config, context.repo_dir) == [
        "app/Dockerfile"
    ]


# operators ------------------------------------------------------------------


def test_mutation_context_expected_names_success(context):
    assert context.expected_names() == ["db", "web"]


def test_reserialize_success(context):
    before = _compose(context)

    mutation = operators.reserialize(context)

    assert "docker-compose.yml" in mutation.file
    assert _compose(context) == before


def test_wrong_target_port_success(context):
    mutation = operators.wrong_target_port(context)

    assert mutation.site == "Service/db"
    assert _documents(context, "k8s/db.yaml")[1]["spec"]["ports"][0]["targetPort"] == (
        "pg-iacval"
    )


def test_wrong_selector_success(context):
    mutation = operators.wrong_selector(context)

    assert mutation.change == "selector.app: db -> db-iacval"


def test_wrong_container_port_success(context):
    operators.wrong_container_port(context)

    assert _container(context, "k8s/db.yaml")["ports"][0]["containerPort"] == 6432


@pytest.mark.parametrize("port, expected", [(80, 1080), (65000, 64000)])
def test_shift_port_success(port, expected):
    assert operators._shift_port(port) == expected


def test_wrong_compose_port_success(context):
    mutation = operators.wrong_compose_port(context)

    assert mutation.site == "services.db"
    assert _compose(context)["db"]["ports"] == ["5432:6432"]


def test_wrong_connection_env_compose_success(context):
    mutation = operators.wrong_connection_env_compose(context)

    assert mutation.site == "services.web.environment.DB_URL"
    assert _compose(context)["web"]["environment"]["DB_URL"] == (
        "postgres://db-iacval:5432/app"
    )


def test_wrong_connection_env_compose_success_when_list(context):
    services = _compose(context)
    services["web"]["environment"] = {}
    write_yaml(context.repo_dir / "docker-compose.yml", [{"services": services}])

    operators.wrong_connection_env_compose(context)

    assert _compose(context)["worker"]["environment"] == ["QUEUE=db-iacval"]


def test_wrong_connection_env_k8s_success(context):
    mutation = operators.wrong_connection_env_k8s(context)

    assert mutation.change == "DB_HOST: db -> db-iacval"


def test_duplicate_host_port_success(context):
    mutation = operators.duplicate_host_port(context)

    assert mutation.site == "services.web"
    assert _compose(context)["web"]["ports"] == ["8080:8080", "5432:5432"]


def test_duplicate_host_port_success_when_one_service(context):
    write_yaml(
        context.repo_dir / "docker-compose.yml",
        [{"services": {"db": {"image": "postgres:17", "ports": ["5432:5432"]}}}],
    )

    assert operators.duplicate_host_port(context) is None


def test_image_tag_operators_success(context):
    assert operators.latest_tag_k8s(context).change == (
        "image: postgres:17 -> postgres:latest"
    )
    assert operators.missing_tag_compose(context).change == (
        "image: postgres:17 -> postgres:iacval-missing"
    )


def test_image_tag_operators_success_when_first_image_unpinned(context):
    operators.latest_tag_k8s(context)
    operators.latest_tag_compose(context)

    assert operators.latest_tag_k8s(context).site == "Deployment/cache/cache"
    assert operators.latest_tag_compose(context) is None


@pytest.mark.parametrize(
    "depends_on, expected",
    [
        ({"db": {}}, {"db": {}, "iacval-missing": {"condition": "service_started"}}),
        (None, ["iacval-missing"]),
    ],
)
def test_missing_dependency_success(context, depends_on, expected):
    services = _compose(context)
    services["db"]["depends_on"] = depends_on
    write_yaml(context.repo_dir / "docker-compose.yml", [{"services": services}])

    mutation = operators.missing_dependency(context)

    assert mutation.site == "services.db"
    assert _compose(context)["db"]["depends_on"] == expected


def test_untagged_base_image_success(context):
    mutation = operators.untagged_base_image(context)

    assert mutation.file == "app/Dockerfile"
    lines = (context.repo_dir / "app/Dockerfile").read_text().splitlines()
    assert lines[2] == "FROM alpine"


def test_untagged_base_image_success_when_no_tag(context):
    (context.repo_dir / "app/Dockerfile").write_text("FROM alpine\n")

    assert operators.untagged_base_image(context) is None


def test_wrong_probe_port_success(context):
    mutation = operators.wrong_probe_port(context)

    assert mutation.change == "httpGet.port: 5432 -> 6432"


def test_failing_healthcheck_success(context):
    operators.failing_healthcheck(context)

    assert _compose(context)["db"]["healthcheck"]["test"] == ["CMD-SHELL", "exit 1"]


def test_missing_service_success(context):
    mutation = operators.missing_service(context)

    assert mutation.site == "Service/db"
    assert len(_documents(context, "k8s/db.yaml")) == 1


def test_missing_healthcheck_success(context):
    mutation = operators.missing_healthcheck(context)

    assert mutation.site == "services.db"
    assert "healthcheck" not in _compose(context)["db"]


def test_root_user_success(context):
    mutation = operators.root_user(context)

    assert mutation.change == "USER app deleted"
    assert "USER" not in (context.repo_dir / "app/Dockerfile").read_text()


def test_privileged_operators_success(context):
    operators.privileged_k8s(context)
    operators.privileged_compose(context)

    assert _container(context, "k8s/db.yaml")["securityContext"] == {"privileged": True}
    assert _compose(context)["db"]["privileged"] is True


def test_invalid_field_type_success(context):
    operators.invalid_field_type(context)

    assert _documents(context, "k8s/db.yaml")[0]["spec"]["replicas"] == "two"


def test_broken_yaml_operators_success(context):
    compose = operators.broken_yaml_compose(context)
    manifest = operators.broken_yaml_k8s(context)

    assert compose.file == "docker-compose.yml"
    assert manifest.file == "k8s/db.yaml"
    for path in ("docker-compose.yml", "k8s/db.yaml"):
        with pytest.raises(yaml.YAMLError):
            list(yaml.safe_load_all((context.repo_dir / path).read_text()))


def test_broken_yaml_success_when_no_breaking_line(context):
    (context.repo_dir / "docker-compose.yml").write_text("services: {}\n")

    assert operators.broken_yaml_compose(context) is None


def test_invalid_instruction_success(context):
    mutation = operators.invalid_instruction(context)

    assert mutation.site == "line 4"
    lines = (context.repo_dir / "app/Dockerfile").read_text().splitlines()
    assert lines[3] == "RUNN echo iacval"


@pytest.mark.parametrize("operator", catalog.OPERATORS, ids=lambda op: op.mutant_id)
def test_operators_success_when_target_has_no_site(empty_context, operator):
    (empty_context.repo_dir / "app/Dockerfile").write_text("# no stage\n")
    config = TargetConfig.from_dict({**EMPTY_TARGET, "dockerfiles": ["app/Dockerfile"]})

    assert operator.apply(MutationContext(config, empty_context.repo_dir)) is None


def test_get_operators_success():
    assert len(catalog.get_operators()) == len(catalog.OPERATORS)
    assert [op.mutant_id for op in catalog.get_operators(["M05"])] == [
        "M05-compose",
        "M05-kubernetes",
    ]
    assert [op.mutant_id for op in catalog.get_operators(["M10-dockerfile"])] == [
        "M10-dockerfile"
    ]


def test_operator_kinds_success():
    kinds = {op.kind for op in catalog.OPERATORS}

    assert kinds == set(FileKind)
