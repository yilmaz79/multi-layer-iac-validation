# Multi-Layer IaC Validation Framework

Research code and replication materials for **A Multi-Layer Validation Framework for Infrastructure as Code: A Mutation-Based Empirical Evaluation**.

The framework checks Dockerfiles, Docker Compose configurations and Kubernetes manifests. It combines static checks, 15 structural rules and nine runtime checks. Project-specific YAML files describe which artifacts to inspect and which service behaviors to test.

[Validation guide](GUIDE.md) · [RQ3 experiment](rq3/README.md) · [Pinned projects](rq3/projects.tsv) · [Research questions](study/questions.csv)

## Verify the comparative results

From the repository root, use Python 3.10 or later. The audit works offline with the standard library.

```sh
python rq3/verify.py
```

This command verifies 83 framework runs, including 12 baselines and four controls, and reconstructs the RQ3 comparisons from the recorded diagnostic evidence. To repeat the six-tool experiment on Linux, follow the [replication guide](rq3/README.md). The GitLab job `rq3-audit` runs the offline check only.

## Research questions and findings

| Question | Main observation | Data |
|---|---|---|
| RQ1 · How effective is the proposed multi-layer validation framework in detecting different categories of IaC defects? | The complete strategy detected 61 of 67 mutants (91.04%) across four projects. | [Table 8](study/detection.csv) |
| RQ2 · To what extent do static, structural, and runtime validation layers complement each other in detecting IaC defects? | Static, structural and runtime checks uniquely detected 1, 13 and 15 mutants, respectively. | [Table 9](study/layers.csv) · [Table 10](study/strategies.csv) |
| RQ3 · How do the defect detection capabilities of the proposed framework compare with and complement those of existing IaC validation tools? | S4 detected 20/30, the six external tools collectively detected 18/30, and their union with S4 detected 23/30. | [Table 11](rq3/results/table11.csv) · [Overlap](rq3/results/overlap.csv) |
| RQ4 · What is the trade-off between fault detection effectiveness and execution cost across different validation strategies of the proposed framework? | Runtime checks accounted for 98.36–99.76% of mean baseline time and added 15 detections to S4. | [Table 12](study/timing.csv) |

**Evidence scope.** The files in `study/` transcribe the manuscript's aggregate tables. Original per-run S7 runtime logs and raw timing measurements are not included. The [RQ3 evidence](rq3/evidence.zip) supports the separate Linux comparison of static and structural checks. Its 30-case subset contains 25 Kubernetes and five Dockerfile mutants. The difference in total detections originated in P1. These exploratory results do not establish a general ranking of tools.

## Framework architecture

1. **Preparation.** Resolve Docker Compose files, parse Dockerfile stages and render Kubernetes resources from plain manifests, Helm or Kustomize.
2. **Static analysis.** Run Hadolint, Kubeconform and Docker Compose configuration checks.
3. **Structural validation.** Check image properties, dependencies, port declarations and consistency across artifacts.
4. **Runtime testing.** Deploy selected services in Docker Compose or a temporary kind cluster and test readiness, HTTP responses and connectivity.
5. **Reporting.** Export JUnit XML and JSON summaries for each selected layer.

## Reproduce the framework evaluation

Use Python 3.13 and Poetry 2.4.1. The full experiment requires Git, a running Docker daemon, Docker Compose, kind, kubectl, Helm, Hadolint and Kubeconform. See the [CI image definition](ci/Dockerfile) and [validation guide](GUIDE.md). Use a dedicated test environment with network access. Runtime tests build and pull images, start containers and create temporary clusters.

```sh
poetry install
poetry run pytest -q tests
poetry run python -m evaluation run --target targets/voting-app.yaml --wait-timeout 180
poetry run python -m evaluation run --target targets/petclinic.yaml --wait-timeout 300
poetry run python -m evaluation run --target targets/aks-store.yaml --wait-timeout 180
poetry run python -m evaluation run --target targets/online-boutique.yaml --wait-timeout 180
poetry run python -m evaluation summarize
```

Use a clean checkout for a fresh experiment. Completed cases are reused by default. The evaluation writes summaries to `.work/eval/`. The original workstation study pre-pulled external images. Table 12 summarizes three baseline runs per project and a separate GitLab pipeline. Hardware, image caches, service readiness and runner settings affect elapsed times.

## Repository map

| Path | Contents |
|---|---|
| [iac_validator](iac_validator/) | Validator and test suites |
| [evaluation](evaluation/) | Operators M01–M19, M00 control, runner and analysis |
| [targets](targets/) | Pinned project configurations and self-validation target |
| [tests](tests/) | Unit tests for the validator and experiment code |
| [study](study/) | Research questions and manuscript summary tables |
| [rq3](rq3/) | Six-tool comparison, diagnostic evidence, paired results and scripts |
| [templates](templates/) · [CI configuration](.gitlab-ci.yml) | Reusable validation jobs and project pipeline |

## Contributors and provenance

Ali Günay developed the original IaC Validator and fault-injection evaluation for the BYZ695 graduation project at Hacettepe University. This research package builds on source snapshot `a9c0a7c792f79b586e7af7ee9c14ff4045315bbf`. The manuscript and comparative study materials are maintained by Nebi Yılmaz.

## Citation

When using these materials, cite the manuscript *A Multi-Layer Validation Framework for Infrastructure as Code: A Mutation-Based Empirical Evaluation* and include the [repository URL](https://gitlab.com/Nebiyilmaz79/multi-layer-iac-validation) and the exact commit used. To obtain the local commit identifier, run `git rev-parse HEAD`.
