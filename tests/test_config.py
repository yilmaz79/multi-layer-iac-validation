import pytest

from iac_validator.config import (
    DEFAULT_KIND_NODE_IMAGE,
    ConnectionExpectation,
    ImageBuild,
    KubernetesRuntimeSettings,
    KubernetesSourceType,
    Layer,
    PrepareStep,
    RuntimeSettings,
    ServiceExpectation,
    StaticSettings,
    TargetConfig,
    load_target_config,
)
from tests.conftest import TEST_COMMIT


def test_target_config_from_dict_success(target_config_data):
    config = TargetConfig.from_dict(target_config_data)

    assert config.name == "test-project"
    assert config.commit == TEST_COMMIT
    assert config.dockerfiles == ("test-app/Dockerfile",)
    assert config.compose.files == ("docker-compose.yml",)
    assert config.compose.profiles == ("test-profile",)
    assert config.compose.runtime_exclude == ()
    assert [source.type for source in config.kubernetes] == [
        KubernetesSourceType.PLAIN,
        KubernetesSourceType.KUSTOMIZE,
        KubernetesSourceType.HELM,
    ]
    assert config.kubernetes[2].values == ("values-test.yaml",)
    assert config.kubernetes[2].release_name == "test-release"
    assert [source.deploy for source in config.kubernetes] == [True, True, True]
    assert config.ignored_rules == frozenset({"DF-04"})
    assert config.services == (
        ServiceExpectation(name="test-app", port=80, http_path="/", http_status=200),
        ServiceExpectation(name="test-db", port=5432),
    )
    assert config.connections == (
        ConnectionExpectation(source="test-app", target="test-db", port=5432),
    )


def test_target_config_from_dict_success_when_runtime_exclude_given(
    target_config_data,
):
    target_config_data["compose"]["runtime_exclude"] = ["test-ai"]

    config = TargetConfig.from_dict(target_config_data)

    assert config.compose.runtime_exclude == ("test-ai",)


def test_target_config_from_dict_success_when_deploy_false(target_config_data):
    target_config_data["kubernetes"]["sources"][2]["deploy"] = False

    config = TargetConfig.from_dict(target_config_data)

    assert [source.deploy for source in config.kubernetes] == [True, True, False]


def test_target_config_from_dict_success_when_optional_keys_missing(target_config_data):
    data = {key: target_config_data[key] for key in ("name", "repo", "commit")}

    config = TargetConfig.from_dict(data)

    assert config.dockerfiles == ()
    assert config.compose is None
    assert config.kubernetes == ()
    assert config.ignored_rules == frozenset()
    assert config.services == ()
    assert config.connections == ()
    assert config.static == StaticSettings()
    assert config.runtime == RuntimeSettings()


@pytest.mark.parametrize(
    "key, value, message",
    [
        ("commit", "test-commit", "Commit must be a full 40 character SHA."),
        (
            "repo",
            "http://test-git.example.com/test-project",
            "Repository must be an HTTPS URL.",
        ),
    ],
)
def test_target_config_from_dict_fail_when_value_invalid(
    target_config_data, key, value, message
):
    with pytest.raises(ValueError, match=message):
        TargetConfig.from_dict({**target_config_data, key: value})


def test_static_settings_from_dict_success():
    settings = StaticSettings.from_dict(
        {
            "hadolint_failure_threshold": "warning",
            "kubernetes_version": "1.33.0",
            "schema_locations": ["default", "test-schemas/{{ .ResourceKind }}.json"],
            "ignore_missing_schemas": True,
        }
    )

    assert settings == StaticSettings(
        hadolint_failure_threshold="warning",
        kubernetes_version="1.33.0",
        schema_locations=("default", "test-schemas/{{ .ResourceKind }}.json"),
        ignore_missing_schemas=True,
    )


def test_target_config_from_dict_success_when_static_given(target_config_data):
    config = TargetConfig.from_dict(
        {**target_config_data, "static": {"hadolint_failure_threshold": "info"}}
    )

    assert config.static.hadolint_failure_threshold == "info"


def test_static_settings_from_dict_fail_when_threshold_unknown():
    with pytest.raises(ValueError, match="hadolint_failure_threshold must be one of"):
        StaticSettings.from_dict({"hadolint_failure_threshold": "test-level"})


def test_target_config_from_dict_success_when_repo_and_commit_missing(
    target_config_data,
):
    del target_config_data["repo"]
    del target_config_data["commit"]

    config = TargetConfig.from_dict(target_config_data)

    assert config.repo == ""
    assert config.commit == ""


@pytest.mark.parametrize("key", ["repo", "commit"])
def test_target_config_from_dict_fail_when_repo_or_commit_missing(
    target_config_data, key
):
    del target_config_data[key]

    with pytest.raises(ValueError, match="Repo and commit must be given together"):
        TargetConfig.from_dict(target_config_data)


def test_target_config_from_dict_fail_when_key_missing(target_config_data):
    del target_config_data["name"]

    with pytest.raises(KeyError):
        TargetConfig.from_dict(target_config_data)


def test_load_target_config_success(tmp_path):
    config_path = tmp_path / "test-target.yaml"
    config_path.write_text(
        f"name: test-project\nrepo: https://test-git.example.com/test-project\ncommit: {TEST_COMMIT}\n",
        encoding="utf-8",
    )

    config, success = load_target_config(config_path)

    assert success is True
    assert config.name == "test-project"


@pytest.mark.parametrize(
    "content",
    [
        "name: [test-project",
        "name: test-project\nrepo: https://test-git.example.com/test-project\n",
        "- test-item\n",
    ],
)
def test_load_target_config_fail_when_content_invalid(tmp_path, content):
    config_path = tmp_path / "test-target.yaml"
    config_path.write_text(content, encoding="utf-8")

    config, success = load_target_config(config_path)

    assert success is False
    assert config is None


def test_load_target_config_fail_when_file_missing(tmp_path):
    config, success = load_target_config(tmp_path / "test-missing.yaml")

    assert success is False
    assert config is None


def test_layer_str():
    assert str(Layer.STRUCTURAL) == "structural"
    assert str(KubernetesSourceType.HELM) == "helm"


def test_runtime_settings_from_dict_success():
    settings = RuntimeSettings.from_dict(
        {
            "wait_timeout_in_sec": 60,
            "probe_image": "test-probe:1.0",
            "base_image_overrides": {"test-base:1.0": "test-base:2.0"},
        }
    )

    assert settings == RuntimeSettings(
        wait_timeout_in_sec=60,
        probe_image="test-probe:1.0",
        base_image_overrides=(("test-base:1.0", "test-base:2.0"),),
    )


def test_kubernetes_runtime_settings_from_dict_success():
    settings = KubernetesRuntimeSettings.from_dict({"node_image": "test-node:1.0"})

    assert settings == KubernetesRuntimeSettings(node_image="test-node:1.0")


def test_kubernetes_runtime_settings_from_dict_success_when_cpu_scale_given():
    settings = KubernetesRuntimeSettings.from_dict({"cpu_request_scale": 0.25})

    assert settings.cpu_request_scale == 0.25


def test_kubernetes_runtime_settings_default_cpu_scale_success():
    assert KubernetesRuntimeSettings.from_dict({}).cpu_request_scale == 1.0


@pytest.mark.parametrize("scale", [0, -0.5, 1.5])
def test_kubernetes_runtime_settings_from_dict_fail_when_cpu_scale_out_of_range(
    scale,
):
    with pytest.raises(ValueError, match="cpu_request_scale"):
        KubernetesRuntimeSettings.from_dict({"cpu_request_scale": scale})


def test_kubernetes_runtime_settings_from_dict_fail_when_builds_given():
    with pytest.raises(ValueError, match="moved to runtime.builds"):
        KubernetesRuntimeSettings.from_dict({"builds": {}})


def test_runtime_settings_from_dict_success_when_builds_and_prepare_given():
    settings = RuntimeSettings.from_dict(
        {
            "prepare": [
                {
                    "image": "test-jdk:1.0",
                    "command": ["./mvnw", "package"],
                    "env": {"MAVEN_OPTS": "-Dtest=1"},
                }
            ],
            "builds": {
                "test-group/test-app": {"context": "test-app"},
                "test-group/test-worker": {
                    "context": ".",
                    "dockerfile": "test-worker/Dockerfile",
                    "args": {"ARTIFACT_NAME": "test-worker-1.0", "PORT": 8080},
                },
            },
        }
    )

    assert settings.prepare == (
        PrepareStep(
            image="test-jdk:1.0",
            command=("./mvnw", "package"),
            env=(("MAVEN_OPTS", "-Dtest=1"),),
        ),
    )
    assert settings.builds == (
        ImageBuild(image="test-group/test-app", context="test-app"),
        ImageBuild(
            image="test-group/test-worker",
            context=".",
            dockerfile="test-worker/Dockerfile",
            args=(("ARTIFACT_NAME", "test-worker-1.0"), ("PORT", "8080")),
        ),
    )


@pytest.mark.parametrize("command", ["./mvnw package", []])
def test_prepare_step_from_dict_fail_when_command_invalid(command):
    with pytest.raises(ValueError, match="must be a list"):
        PrepareStep.from_dict({"image": "test-jdk:1.0", "command": command})


def test_runtime_settings_from_dict_success_when_kubernetes_missing():
    settings = RuntimeSettings.from_dict({"kubernetes": None})

    assert settings.kubernetes == KubernetesRuntimeSettings()
    assert settings.kubernetes.node_image == DEFAULT_KIND_NODE_IMAGE


def test_target_config_from_dict_success_when_runtime_given(target_config_data):
    config = TargetConfig.from_dict(
        {**target_config_data, "runtime": {"wait_timeout_in_sec": 30}}
    )

    assert config.runtime.wait_timeout_in_sec == 30
