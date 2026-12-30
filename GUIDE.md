## Overview

The validator is built on pytest. How a target repository is tested is
defined only in a target configuration YAML file under `targets/`; the test
suites are generic and contain no project-specific code. Results of every
layer are reported as pytest results in a JUnit XML report and a JSON summary.

### Key Features

1. **Layered validation:** cheap checks run first (static, structural, then
   runtime), so an error is caught in the earliest possible layer.
2. **Cross-file structural rules:** Dockerfile, Compose and Kubernetes models
   are checked for consistency with each other, for example Service
   `targetPort` against `containerPort`.
3. **Project independence:** differences between target projects live only in
   the target configuration.
4. **Pinned targets:** target repositories are cloned at a fixed commit and
   never modified.

The sections below describe the three layers and the GitLab validation template.

## Usage Guide

The following labels summarize CLI options. For the exact flag names run
`poetry run iac-validator --help`. The template inputs are listed separately below.

| VARIABLE | DEFAULT | DESCRIPTION | REQUIRED |
|----------|---------|-------------|----------|
| TARGET | | Path of the target configuration YAML file. | X |
| LAYER | all layers | Validation layer to run: `static`, `structural` or `runtime`. | |
| RUNTIME_ENV | all environments | Environment of the runtime layer to run (`--runtime-env`, repeatable): `compose` or `kubernetes`. | |
| WORK_DIR | `.work` | Directory the target repositories are cloned into. | |
| REPO_DIR | | Existing checkout to validate as it is, e.g. the repository of a CI job; the target then needs no `repo` and `commit`. | |
| REPORT_DIR | `reports` | Directory the JUnit XML report and the JSON summary are written to. | |
| DRY_RUN | False | Do not clone or check out the target repository. | |
| LOGLEVEL_CMDLINE | INFO | Log level of the console output. | |
| LOGLEVEL | DEBUG | Log level of the log file. | |
| LOGPATH | `log/iac_validator.log` | Path of the log file. | |

Example run of the structural layer against the first target project:

```shell
poetry run iac-validator --target targets/voting-app.yaml --layer structural
```

### GitLab CI/CD Integration

A project adds the validation jobs to its pipeline by including the template
and describing its IaC files in a target configuration without `repo` and
`commit`; the jobs then validate the checkout of the pipeline:

```yaml
include:
  - project: Nebiyilmaz79/multi-layer-iac-validation
    ref: main
    file: templates/iac-validation.gitlab-ci.yml
    inputs:
      target: .iac-validator.yaml
```

The template defines the jobs `iac-static`, `iac-structural` and `iac-runtime`.
They run in merge request and default branch pipelines when IaC files change,
and publish the JUnit XML report. The runtime job uses a `docker:dind` service
and needs a runner that allows privileged containers.

| INPUT | DEFAULT | DESCRIPTION |
|-------|---------|-------------|
| `target` | `.iac-validator.yaml` | Path of the target configuration YAML. |
| `repo-dir` | `$CI_PROJECT_DIR` | Checkout to validate; empty clones the pinned repo and commit of the target. |
| `image` | `registry.gitlab.com/nebiyilmaz79/multi-layer-iac-validation/ci:latest` | CI image of the validator, built from `ci/Dockerfile`. |
| `stage` | `test` | Stage of the jobs. |
| `job-prefix` | `iac` | Prefix of the job names, to include the template more than once. |
| `runtime` | `true` | Whether the runtime job runs. |
| `allow-failure` | `false` | Whether failed jobs only warn instead of blocking the pipeline. |
| `changes` | IaC file patterns | Paths whose change starts the jobs. |

The pipeline of this repository builds the CI image, runs the unit tests and
validates the target projects (`targets-*` jobs) and its own `ci/Dockerfile`
(`self-*` jobs).

## Preparation

1. **Repository Checkout:**

    The target repository is cloned into `WORK_DIR` and checked out at the
    commit pinned in the target configuration. An existing clone is reused.
    A checkout given with `REPO_DIR` is used as it is.

2. **Rendering:**

    Dockerfiles are parsed into build stages, Compose files are resolved with
    `docker compose config` and Kubernetes manifests are read as plain files,
    built with `kubectl kustomize` or rendered with `helm template`.

## Static Validation

1. **Dockerfile Linting:**

    Every configured Dockerfile is linted with hadolint, using the hadolint
    configuration and inline ignores of the target repository. Violations at
    or above `static.hadolint_failure_threshold` fail the test, the others are
    reported as pytest warnings.

2. **Kubernetes Schema Validation:**

    Every Kubernetes source is validated with kubeconform in strict mode;
    Kustomize and Helm sources are rendered first. Schemas are downloaded on
    the first run and cached in `WORK_DIR/kubeconform-cache`.

3. **Compose Validation:**

    The Compose files are validated with `docker compose config --quiet`.

A missing command line tool skips the related test instead of failing it.

| **Setting** | **Default** | **Description** |
|-------------|-------------|-----------------|
| `static.hadolint_failure_threshold` | `error` | Lowest hadolint level that fails the test: `error`, `warning`, `info` or `style`. |
| `static.kubernetes_version` | latest | Kubernetes version the schemas are selected for, for example `1.33.0`. |
| `static.schema_locations` | kubeconform default | Additional schema locations, for example for custom resources. |
| `static.ignore_missing_schemas` | False | Skip resources without a schema instead of failing. |

## Structural Validation

1. **Parsing:**

    Every configured file type must be readable and parseable; a failure is
    reported by the `test_parse` test of that file type.

2. **Rules:**

    Each structural rule is a separate test. Error findings fail the test,
    warning findings are reported as pytest warnings. Rules can be disabled
    per target with `structural.ignore`.

| **Rule** | **Description** |
|----------|-----------------|
| DF-01 | Base images have a fixed tag or digest. |
| DF-02 | The final stage of an image that serves ports declares `EXPOSE`. |
| DF-03 | The final stage does not run as root. |
| DF-04 | The final stage defines a `HEALTHCHECK` (warning). |
| CO-01 | Every `depends_on` entry refers to a defined service. |
| CO-02 | No two services publish the same host port. |
| CO-03 | A `service_healthy` dependency defines a healthcheck. |
| CO-04 | Pulled service images have a fixed tag or digest. |
| K8-01 | Every Service selector matches a workload. |
| K8-02 | Every Service `targetPort` is declared by the selected containers. |
| K8-03 | Every probe port is declared by its container. |
| K8-04 | Container images have a fixed tag or digest. |
| K8-05 | Containers define resource requests and limits (warning). |
| X-01 | Dockerfile, Compose and Kubernetes declare the same ports. |
| X-02 | Host names used by services exist in Compose and Kubernetes. |

| **File Name** | **Description** |
|---------------|-----------------|
| `reports/<target>-junit.xml` | JUnit XML report with one test case per rule, Dockerfile or Kubernetes source and the findings as properties. |
| `reports/<target>-<UTC time>.json` | JSON summary of the run: total duration, exit code, test counts and summed durations per layer, and the outcome, duration, failure message and findings of every test. |
| `log/iac_validator.log` | Log file of the run. |

## Runtime Validation

1. **Start:** The Compose services are built and started with
    `docker compose up --wait` under the project name `iacval-<target>`.
2. **Checks:** RT-01 containers are running and healthy, RT-02 expected
    ports accept connections, RT-03 HTTP endpoints return the expected status,
    RT-04 services can connect to their dependencies. Checks run in a probe
    container that shares the network of the service container.
3. **Cleanup:** The project is removed with `docker compose down --volumes`
    whatever the result is.

The Kubernetes manifests are validated in a temporary kind cluster:

1. **Start:** A kind cluster `iacval-<target>-<random>` is created with its
    own kubeconfig file in the work directory. Images listed in
    `runtime.builds` are built from the pinned commit; local images
    are loaded with `kind load image-archive`; the manifests are applied.
2. **Checks:** RK-01 workloads are rolled out, RK-02 Services have ready
    endpoints, RK-03 expected Services forward to the container port and
    accept connections, RK-04 HTTP endpoints return the expected status
    through the Service, RK-05 source pods can connect to their dependencies.
    Checks run in ephemeral probe containers added with `kubectl debug`.
3. **Cleanup:** The cluster and its kubeconfig file are deleted whatever the
    result is.

| **Setting** | **Default** | **Description** |
|-------------|-------------|-----------------|
| `runtime.wait_timeout_in_sec` | 300 | Time the services may take to become healthy. |
| `runtime.probe_image` | `busybox:1.37.0@sha256:…` | Image of the probe container. |
| `runtime.base_image_overrides` | | Base images replaced at build time, for example with a registry mirror. |
| `runtime.kubernetes.node_image` | `kindest/node:v1.37.0@sha256:…` | Node image of the temporary kind cluster. |
| `runtime.kubernetes.cpu_request_scale` | 1.0 | Factor (greater than 0, at most 1) the container CPU requests are multiplied by on the kind cluster, for example `0.25` when the manifests request more CPU than a CI runner has. A container with only a CPU limit gets a scaled request. Limits, the static and the structural layers are not affected. |
| `compose.runtime_exclude` | | Compose services the runtime layer does not start, e.g. ones that need credentials of an external service. The static and structural layers still check them. |
| `runtime.prepare` | | Steps that run before the builds in a container of a pinned image (`{image, command, env}`), with the repository mounted at `/src` as working directory and a cache directory at `/cache` as `HOME`, e.g. a Maven build of the jars the Dockerfiles copy. |
| `runtime.builds` | | Images built from the repository (`{context, dockerfile, args}`) once per run instead of being pulled. They replace the matching image references of Compose services without a build section and of the Kubernetes manifests; `docker.io/app:latest` and `app` match. |
| `kubernetes.sources[].deploy` | true | Whether the source is deployed into the kind cluster. Set it to `false` for alternative packagings of the same application, e.g. a Helm chart next to a Kustomize overlay; the static and structural layers check every source. |

When the Docker daemon runs in another container, such as the `docker:dind`
service of GitLab CI, the environment variable `IACVAL_KIND_API_HOST` names
the host of that daemon. The API server of the kind cluster is then served on
all interfaces of the daemon host, the host name is added to its certificate
and the kubeconfig of the cluster points to it.

## Fault Injection Evaluation

The `evaluation` package measures how many injected IaC defects the validator detects. It is not part of the validator itself.

```bash
# Baseline runs (default 3) and all mutants of one target; results in .work/eval/<target>/
poetry run python -m evaluation run --target targets/voting-app.yaml
# Only some operators, e.g. while trying them out
poetry run python -m evaluation run --target targets/voting-app.yaml --operators M01,M04-compose
# A shorter runtime wait timeout (s) than the target configuration, used for the evaluation only
poetry run python -m evaluation run --target targets/voting-app.yaml --wait-timeout 180
# Result tables of all targets: .work/eval/results.md and .work/eval/mutants.csv
poetry run python -m evaluation summarize
```

- Every mutant is a copy of the pinned checkout with exactly one defect, validated with `--repo-dir`.
- Operators M01–M19 (and the control M00, which only re-serializes the YAML files) are mapped to the Gang of Eight defect categories; see `evaluation/catalog.py`.
- A mutant counts as detected when a test that passed in every baseline run fails, or a failing test reports a new error finding. Tests whose outcome changes between baseline runs are ignored.
- Only the runtime environment a mutant can affect is started (`--runtime-env compose|kubernetes`): Compose files on Compose, manifests on kind, Dockerfiles on both when the runtime layer builds them.
- Runs that already have a result are skipped, so an interrupted evaluation can be continued with the same command.
