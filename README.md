# IaC Validator

IaC Validator tests Dockerfiles, Docker Compose files and Kubernetes manifests
with pytest. It checks individual files, compares configuration across files
and verifies running services in Docker Compose and Kubernetes. The same
tests can run locally or as a quality gate in a GitLab CI/CD pipeline.

[Installation](#installation) · [Validation layers](#static-validation) · [Test reports](#test-reports) · [Fault injection evaluation](#fault-injection-evaluation) · [License](LICENSE.txt)

## Overview

Each project has a YAML file under [targets/](targets/). It specifies the
files to check, the services to start and the connections the application
requires. The validator uses these settings to run the same test suites
against different repositories.

### Key Features

1. **Layered validation.** Run static, structural and runtime tests together
   or select individual layers with `--layer`.
2. **Cross-file checks.** Compare ports declared in Dockerfiles, Compose
   services and Kubernetes workloads. Check that dependencies exist in both
   deployment configurations.
3. **Reproducible checkouts.** Pin a target repository to a commit or use
   `--repo-dir` to validate a local checkout, including uncommitted changes.
4. **Test reports.** Inspect individual findings in JSON or use JUnit XML
   to display failed checks in GitLab.

## Usage Guide

### Installation

Use Python 3.13 and Poetry. Run the following commands from a terminal.

```shell
git clone https://github.com/yilmaz79/multi-layer-iac-validation.git
cd multi-layer-iac-validation
poetry install
poetry run iac-validator --help
```

Install the tools required by the selected layers and target files.
The [CI Dockerfile](ci/Dockerfile) lists the versions used in the pipeline.

| Layer | Tools |
|-------|-------|
| Static | Hadolint for Dockerfiles, Docker Compose for Compose files and Kubeconform for Kubernetes manifests. |
| Structural | Docker Compose for Compose resolution, Helm for charts and kubectl for Kustomize overlays. Plain manifests and Dockerfiles are parsed locally. |
| Runtime | A running Docker daemon, Docker Compose for Compose targets, and kind and kubectl for Kubernetes targets. |

### Running the Validator

To try the structural checks without deploying any services, validate
this repository's own [CI Dockerfile](ci/Dockerfile).

```shell
poetry run iac-validator --target targets/iac-validator.yaml --repo-dir . --layer structural
```

To run the static and structural layers against the pinned Example Voting
App checkout, specify both layers.

```shell
poetry run iac-validator --target targets/voting-app.yaml --layer static --layer structural
```

To run only the Compose runtime tests for the same project, use the
following command. Runtime tests build or pull images and start services.
Use a dedicated test environment.

```shell
poetry run iac-validator --target targets/voting-app.yaml --layer runtime --runtime-env compose
```

| Option | Default | Description |
|--------|---------|-------------|
| `--target` | Required | Path to the target YAML file. |
| `--layer` | All layers | Repeat to select `static`, `structural` or `runtime`. |
| `--runtime-env` | All configured environments | Repeat to select `compose` or `kubernetes`. |
| `--work-dir` | `.work` | Directory for repository checkouts and cached files. |
| `--repo-dir` | Pinned checkout | Use an existing directory. The target can then omit `repo` and `commit`. |
| `--report-dir` | `reports` | Directory for JUnit XML and JSON results. |
| `--dry-run` | Off | Skip repository cloning and checkout. |
| `--loglevel-cmdline` | `INFO` | Console log level. |
| `--loglevel` | `DEBUG` | File log level. |
| `--logpath` | `log/iac_validator.log` | Log file path. |

### GitLab CI/CD Integration

A project adds the validation jobs to its pipeline by including the template
and describing its IaC files in a target configuration without `repo` and
`commit`. The jobs validate the pipeline checkout.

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
| `repo-dir` | `$CI_PROJECT_DIR` | Checkout to validate. An empty value clones the pinned repo and commit of the target. |
| `image` | `registry.gitlab.com/nebiyilmaz79/multi-layer-iac-validation/ci:latest` | CI image of the validator, built from `ci/Dockerfile`. |
| `stage` | `test` | Stage of the jobs. |
| `job-prefix` | `iac` | Prefix of the job names, to include the template more than once. |
| `runtime` | `true` | Whether the runtime job runs. |
| `allow-failure` | `false` | Whether failed jobs only warn instead of blocking the pipeline. |
| `changes` | IaC file patterns | Paths whose change starts the jobs. |

The default image must be available in the project registry before another project can use the template. The pipeline of this repository builds the CI image, runs the unit tests and
validates the target projects (`targets-*` jobs) and its own `ci/Dockerfile`
(`self-*` jobs).

The `study-audit` job checks the study tables and archived diagnostics offline.

## Preparation

1. **Repository Checkout**

    The target repository is cloned into `--work-dir` and checked out at the
    commit pinned in the target configuration. An existing clone is reused.
    A checkout given with `--repo-dir` is used as it is.

2. **Rendering**

    Dockerfiles are parsed into build stages, Compose files are resolved with
    `docker compose config` and Kubernetes manifests are read as plain files,
    built with `kubectl kustomize` or rendered with `helm template`.

## Static Validation

1. **Dockerfile Linting**

    Every configured Dockerfile is linted with hadolint, using the hadolint
    configuration and inline ignores of the target repository. Violations at
    or above `static.hadolint_failure_threshold` fail the test, the others are
    reported as pytest warnings.

2. **Kubernetes Schema Validation**

    Every Kubernetes source is validated with kubeconform in strict mode.
    Kustomize and Helm sources are rendered first. Schemas are downloaded on
    the first run and cached in `.work/kubeconform-cache`.

3. **Compose Validation**

    The Compose files are validated with `docker compose config --quiet`.

Check the skipped tests in the report. If a required tool is missing, pytest can skip the corresponding test.

| **Setting** | **Default** | **Description** |
|-------------|-------------|-----------------|
| `static.hadolint_failure_threshold` | `error` | Lowest hadolint level that fails the test: `error`, `warning`, `info` or `style`. |
| `static.kubernetes_version` | latest | Kubernetes version the schemas are selected for, for example `1.33.0`. |
| `static.schema_locations` | kubeconform default | Additional schema locations, for example for custom resources. |
| `static.ignore_missing_schemas` | False | Skip resources without a schema instead of failing. |

## Structural Validation

1. **Parsing**

    Every configured file type must be readable and parseable. A failure is
    reported by the `test_parse` test of that file type.

2. **Rules**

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
| X-01 | Dockerfile, Compose and Kubernetes declare the same ports. Partial overlap generates a warning. Disjoint non-empty sets generate an error. |
| X-02 | Host names used by services exist in Compose and Kubernetes. |

## Runtime Validation

### Docker Compose

1. **Start.** The Compose services are built and started with
    `docker compose up --wait` under the project name `iacval-<target>`.
2. **Checks.** RT-01 containers are running and healthy, RT-02 expected
    ports accept connections, RT-03 HTTP endpoints return the expected status,
    RT-04 services can connect to their dependencies. Checks run in a probe
    container that shares the network of the service container.
3. **Cleanup.** The project is removed with `docker compose down --volumes`
    whatever the result is.

### Kubernetes

The validator deploys the manifests in a temporary kind cluster.

1. **Start.** A kind cluster `iacval-<target>-<random>` is created with its
    own kubeconfig file in the work directory. Images listed in
    `runtime.builds` are built from the pinned commit. Local images
    are loaded with `kind load image-archive`. The manifests are applied.
2. **Checks.** RK-01 workloads are rolled out, RK-02 Services have ready
    endpoints, RK-03 expected Services forward to the container port and
    accept connections, RK-04 HTTP endpoints return the expected status
    through the Service, RK-05 source pods can connect to their dependencies.
    Checks run in ephemeral probe containers added with `kubectl debug`.
3. **Cleanup.** The cluster and its kubeconfig file are deleted whatever the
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
| `kubernetes.sources[].deploy` | true | Whether the source is deployed into the kind cluster. Set it to `false` for alternative packagings of the same application, e.g. a Helm chart next to a Kustomize overlay. The static and structural layers check every source. |

When the Docker daemon runs in another container, such as the `docker:dind`
service of GitLab CI, the environment variable `IACVAL_KIND_API_HOST` names
the host of that daemon. The API server of the kind cluster is then served on
all interfaces of the daemon host, the host name is added to its certificate
and the kubeconfig of the cluster points to it.

## Test Reports

| **File Name** | **Description** |
|---------------|-----------------|
| `reports/<target>-junit.xml` | JUnit XML report with one test case per rule, Dockerfile or Kubernetes source and the findings as properties. |
| `reports/<target>-<UTC time>.json` | JSON summary of the run: total duration, exit code, test counts and summed durations per layer, and the outcome, duration, failure message and findings of every test. |
| `log/iac_validator.log` | Log file of the run. |

## Fault Injection Evaluation

The [evaluation package](evaluation/) applies one mutation at a time to a
fresh copy of a [pinned project revision](study/projects.tsv). The same
project and mutant identifiers link the layer results to the findings from
standalone tools. Execution times are reported by project.

The [operator catalog](evaluation/catalog.py) defines M01–M19. For each
applicable combination of project, operator and artifact type, the evaluator
selects one location deterministically. Three unmodified runs establish the
baseline for each project. The M00 control rewrites YAML without changing
its meaning. Neither the baselines nor the controls count toward the 67 mutants.

### Running the Evaluation

To run selected operators against one project, use a separate output
directory for the trial.

```shell
poetry run python -m evaluation --out-dir .work/trial run --target targets/voting-app.yaml --operators M01,M04-compose
poetry run python -m evaluation --out-dir .work/trial summarize
```

To evaluate all four projects with the study's local readiness timeouts,
run the commands below. The evaluation reuses completed runs in the output
directory. Start with a fresh directory when changing the configuration.

```shell
poetry run python -m evaluation run --target targets/voting-app.yaml --wait-timeout 180
poetry run python -m evaluation run --target targets/petclinic.yaml --wait-timeout 300
poetry run python -m evaluation run --target targets/aks-store.yaml --wait-timeout 180
poetry run python -m evaluation run --target targets/online-boutique.yaml --wait-timeout 180
poetry run python -m evaluation summarize
```

The summary command writes `.work/eval/results.md` and
`.work/eval/mutants.csv`. The evaluation ignores unstable baseline tests.
A stable test that newly fails or reports an additional error finding
counts as a detection. Only deployment environments affected by the
mutation are started.

To collect standalone tool findings for the same project revisions, run
the following command on Linux x86-64 with Bash, curl, Python 3.13 and
3.12, pip, venv, network access and several GB of free disk space.

```shell
bash scripts/compare.sh
```

The script downloads pinned inputs and tools, installs the validator and
Checkov in separate environments and runs static and structural checks
without deploying services. Each run writes its inputs, diagnostics and
reports to a new directory under `.work/`. The script checks the resulting
decisions against the archived records. A rendering failure for P3/M18 is
expected during Kustomize processing.

### Evaluation Results

| Question | Measurement | Result | Data |
|----------|-------------|--------|------|
| RQ1 · Which defects are detected? | Detection rate by category and project | All three layers together detected 61 of 67 mutants (91.04%). | [Detection](study/detection.csv) |
| RQ2 · What does each layer add? | Mutants detected by only one layer | Static checks alone accounted for 1 unique detection, structural checks for 13 and runtime tests for 15. | [Layers](study/layers.csv) · [Strategies](study/strategies.csv) |
| RQ3 · Which detections do the tools share? | Overlap on 30 paired cases | Both approaches detected 15 mutants. S4 alone detected 5 more and standalone tools alone detected 3 more, for 23 in total. | [Tools](study/tools.csv) · [Overlap](study/overlap.csv) |
| RQ4 · What does runtime testing cost? | Runtime share of mean baseline time and additional detections | Runtime tests accounted for 98.36–99.76% of baseline time across projects and added 15 detections to S4. | [Timing](study/timing.csv) · [Strategies](study/strategies.csv) |

The seven strategies combine layer detections by set union. A mutant
counts once per strategy, regardless of how many checks fail. Static and
structural checks together (S4) detected 46 of 67 mutants. Adding runtime
tests (S7) raised the count to 61. The Windows 11 study measured baseline
times over three runs per project. Its aggregate tables are available here.
The original per-run S7 logs and raw timing measurements are unavailable
in this repository.

The exploratory Linux comparison used S4 on [30 paired cases](study/paired_30.csv).
The tools lacked comparable coverage for 27 Compose cases, and parsers
rejected 10 other syntax cases at different stages. The [exclusion list](study/excluded_37.csv)
records each decision. The remaining cases comprised 25 Kubernetes mutants
and five Dockerfile mutants (four M10 and one M15). S4 detected 20 of 30
and the standalone tools collectively detected 18 of 30. The two-case
difference came entirely from P1. The subset was selected after checking
tool compatibility and execution outcomes. S4 itself uses Hadolint and
Kubeconform, and the tools cover different defect categories.

### Scoring and Verification

The [analysis code](evaluation/analysis.py) compares stable tests against
the baseline. For standalone tools, a new eligible diagnostic or an increase
in its count relative to the first baseline counts as a detection. The other
two baselines and M00 serve as consistency checks. Each tool's denominator
includes only applicable artifacts.

| Tool | Version | Input and scoring |
|---|---|---|
| Hadolint | 2.15.1 | Configured Dockerfiles. New error-level findings keyed by code and file index. Four DL3006 warnings do not count. |
| Kubeconform | 0.8.0 | Standalone default schema validation. Compare invalid resource counts with the clean baseline. Integrated checks use strict mode. |
| KubeLinter | 0.7.6 | One manifest directory per case. Compare check ID and object name. |
| Checkov | 3.4.20 | Batch by artifact, downloads skipped. Attribute failed checks by path, then compare check ID and resource or Dockerfile index. |
| Trivy | 0.77.0 | Batch by artifact, embedded checks, no check updates. Compare IDs with resource when available or Dockerfile index. Missing resource metadata limits localization. |
| ConShifu | [Figshare v1](https://doi.org/10.6084/m9.figshare.26511229.v1) | Call analyze_repo for plain materialized manifests after suppressing the example invocation. Only orphan checks are applicable here. No Helm templates are scanned by this tool. |

The standalone Kubernetes inputs use P1 plain manifests, the P3 development overlay rendered by kubectl kustomize, and the P4 release manifest. P2 has no Kubernetes mutation in the subset. S4 also sees alternative packaging where configured and can use cross-artifact context. Dockerfile indices are zero-based in target-file order.

Run the following command from the repository root with Python 3.10 or
later. It uses only the standard library.

```shell
python scripts/verify_results.py
```

The verifier checks file integrity and consistency across the aggregate
tables. It then reconstructs the paired results from [archived diagnostics](study/evidence.zip)
covering 83 S4 runs (12 baselines, four controls and 67 mutants) and the
standalone tool outputs. Use `--out .work/tables` to write the reconstructed
tables. Verification does not rerun the tools or measure execution time.

The [case records](study/results.tsv) are also available as [JSON](study/results.json).
Identify a case by project and mutant. Values of `1` and `0` indicate detection
and no detection, respectively. `NA` marks cases outside the comparison and
`NR` marks checks that did not run. Recorded warnings may fall below the
scoring threshold.

For a cached run, set `IACVAL_CACHE` to an absolute directory containing
`P1.tar.gz` through `P4.tar.gz`, `con.zip` and the tool downloads listed in
[prepare.py](scripts/scanners/prepare.py). To reuse installed environments,
set both `IACVAL_PYTHON` (Python 3.13 executable) and `IACVAL_CHECKOV`
(Python 3.12 Checkov environment directory) to absolute paths.

## Further Information

- [Target configurations](targets/) and [tool versions and checksums](study/versions.txt)
- [Structural rules](iac_validator/structural_checks.py) and [runtime checks](iac_validator/runtime_checks.py)
- [GitLab CI/CD template](templates/iac-validation.gitlab-ci.yml)
- [Research questions](study/questions.csv) and [evaluation data](study/)

Ali Günay developed the original IaC Validator for the BYZ695 graduation
project at Hacettepe University. This repository accompanies the study
*A Multi-Layer Validation Framework for Infrastructure as Code: A Mutation-Based
Empirical Evaluation*. The validator revision used for the Linux comparison
was `a9c0a7c792f79b586e7af7ee9c14ff4045315bbf`.
