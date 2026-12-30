# RQ3 · Comparative effectiveness and complementarity

**Research question.** How do the defect detection capabilities of the proposed framework compare with and complement those of existing IaC validation tools?

This package supports Section 5.3 and Table 11 of *A Multi-Layer Validation Framework for Infrastructure as Code: A Mutation-Based Empirical Evaluation*. It uses the validator from GitLab snapshot `a9c0a7c792f79b586e7af7ee9c14ff4045315bbf`. The original validator, target definitions, mutation operators and pipeline remain unchanged.

## Verify the published counts offline

From the repository root with Python 3.10 or later, run the following commands. No network, scanner installation, Docker daemon or third-party Python library is needed.

```sh
python3 rq3/verify.py
python3 rq3/verify.py --out .work/rq3-tables
```

The first command checks all case decisions against the recorded JSON and verifies all four derived CSVs. The second writes new tables for inspection. The audit reads [evidence.zip](evidence.zip) directly. It recomputes changes in test outcomes and diagnostic sets without running third-party binaries. A mismatch raises an error. The audit checks decisions and rule identifiers, not free-text signal ordering or elapsed times.

## Main results

| Approach | Detected / applicable | MDR |
|---|---:|---:|
| Hadolint | 0/5 | 0.00% |
| Kubeconform | 0/25 | 0.00% |
| KubeLinter | 13/25 | 52.00% |
| Checkov | 11/30 | 36.67% |
| Trivy | 11/30 | 36.67% |
| ConShifu (orphan checks) | 0/25 | 0.00% |
| Union of external tools | 18/30 | 60.00% |
| Static and structural validation (S4) | 20/30 | 66.67% |
| S4 plus external tools | 23/30 | 76.67% |

| Group | Cases | Both | S4 only | External only | Neither | Detected by either |
|---|---:|---:|---:|---:|---:|---:|
| P1 | 8 | 3 | 3 | 1 | 1 | 7 |
| P2 | 1 | 1 | 0 | 0 | 0 | 1 |
| P3 | 10 | 5 | 1 | 1 | 3 | 7 |
| P4 | 11 | 6 | 1 | 1 | 3 | 8 |
| All | 30 | 15 | 5 | 3 | 7 | 23 |
| Dockerfile | 5 | 5 | 0 | 0 | 0 | 5 |
| Kubernetes | 25 | 10 | 5 | 3 | 7 | 18 |

The last two rows regroup the same 30 cases by artifact. The two-case net difference comes entirely from P1. In P3 and P4 each approach added one detection missed by the other. All eight exclusive detections were Kubernetes cases.

| Detected by | Project and operator | Diagnostic |
|---|---|---|
| S4 only | P1, P3 and P4 · M01 | K8-02, changed Service target port |
| S4 only | P1 · M03 | K8-02, changed container port |
| S4 only | P1 · M13 | X-02, deleted Service dependency |
| External only | P1, P3 and P4 · M16 | Privileged Kubernetes container |

## Protocol and interpretation

1. Restore the four pinned [project snapshots](projects.tsv). The configuration files in [targets](../targets) define the analyzed files. In P1–P4 order the targets are voting-app, petclinic, aks-store and online-boutique.
2. For each project take three baseline runs (B1–B3), one M00 YAML reserialization control and one run per applicable project/operator/artifact combination from [the catalog](../evaluation/catalog.py). Each mutation starts from a fresh source copy. The 83 S4 runs include 67 mutants, 12 baselines and four controls. Baseline test outcomes were stable and M00 produced no S4 detections. S4 found 46/67 across the complete benchmark.
3. Exclude all 27 Compose cases first, including two syntax cases, then 10 remaining syntax cases. The external panel lacked comparable Compose coverage and syntax failures occurred at different parser stages. For instance P3/M18 failed during Kustomize rendering. The 30 cases retained include 25 Kubernetes and five Dockerfile mutants (four M10 and one M15). P2 contributes a single Dockerfile case.
4. Compare each mutant with its project's unmodified baseline. For S4 use [the validator's detection procedure](../evaluation/analysis.py). A newly failing stable test or a new error finding on an already failing test counts. Error identity includes rule, file and message. A failed baseline alone does not count. Combine static and structural detections by set union.
5. For each standalone scanner count an additional eligible diagnostic or an increase in a diagnostic count over B1. B2, B3 and M00 provide consistency checks. Use the artifact-specific denominator for each tool. Aggregate by unique project and mutant ID. The union counts an instance once even if several tools flag it. Detection rate is 100 times detections divided by applicable cases.

### Tool settings

| Tool | Version | Input and scoring |
|---|---|---|
| Hadolint | 2.15.1 | Configured Dockerfiles. New error-level findings keyed by code and file index. Four DL3006 warnings do not count. |
| Kubeconform | 0.8.0 | Standalone default schema validation. Compare invalid resource counts with the clean baseline. Integrated checks use strict mode. |
| KubeLinter | 0.7.6 | One manifest directory per case. Compare check ID and object name. |
| Checkov | 3.4.20 | Batch by artifact, downloads skipped. Attribute failed checks by path, then compare check ID and resource or Dockerfile index. |
| Trivy | 0.77.0 | Batch by artifact, embedded checks, no check updates. Compare IDs with resource when available or Dockerfile index. Missing resource metadata limits localization. |
| ConShifu | [Figshare v1](https://doi.org/10.6084/m9.figshare.26511229.v1) | Call analyze_repo for plain materialized manifests after suppressing the example invocation. Only orphan checks are applicable here. No Helm templates are scanned by this tool. |

The standalone Kubernetes inputs use P1 plain manifests, the P3 development overlay rendered by kubectl kustomize, and the P4 release manifest. P2 has no Kubernetes mutation in the subset. S4 also sees alternative packaging where configured and can use cross-artifact context. Dockerfile indices are zero-based in target-file order.

**Limitations.** This is an exploratory comparison. The subset was selected after inspecting compatibility and execution outcomes. Artifact applicability does not imply common support for every defect category. Reporting thresholds differ. S4 includes Hadolint and Kubeconform. The comparison is descriptive and does not establish general superiority. No runtime layer, S7 result, timing comparison or inferential test is included in RQ3.

## Data and audit trail

- [results.json](results/results.json) and [results.tsv](results/results.tsv) contain 67 mutant records with mutation details, layer decisions, scoring keys and diagnostic signals. A record is identified by project plus mutant. A value of 1 indicates detection, 0 indicates no eligible additional finding, NA indicates an out-of-scope comparison and NR means not run. Signals can include non-scoring warnings.
- [paired_30.csv](results/paired_30.csv) contains the paired subset. Union means external tools alone. Combined includes S4.
- [excluded_37.csv](results/excluded_37.csv) documents each exclusion. [table11.csv](results/table11.csv) and [overlap.csv](results/overlap.csv) contain all aggregate counts.
- [evidence.zip](evidence.zip) contains the 83 structured framework summaries, mutation records, per-case standalone diagnostics, render failure information, hashes of external inputs and original batch exports. For public distribution, the collection script removes redundant framework test messages, absolute working paths, embedded source listings and unused scanner fields. Checkov and Trivy exports retain the fields used for scoring. No third-party repositories or binaries are bundled.
- [versions.txt](versions.txt) records versions and SHA-256 checksums. The upstream archive hash identifies the original validator snapshot. [scripts](scripts) contains the acquisition, execution, collection and scoring code. The full experiment retains its unabridged local exports in the generated work directory.

## Repeat the experiment from source

Use an isolated Linux x86-64 environment with Bash, curl, Python 3.13 and 3.12 with venv and pip, internet access and several GB of free disk space. The recorded environments used Python 3.13.5 and 3.12.16. Review third-party dependencies before execution. The command downloads and verifies pinned inputs and executables. It installs [framework packages](requirements.txt) and [Checkov packages](checkov.txt) separately. No services are deployed. A local Docker CLI adapter only forwards Compose configuration requests.

```sh
bash rq3/rerun.sh
```

A unique directory under .work is created for each run. Its path is printed at startup. Source copies, schema cache, per-case reports, full scanner JSON and a new evidence.zip stay there. The last command checks the regenerated evidence against the published decisions. A P3 M18 render error is expected. Investigate other failures before interpreting results. Tool timestamps and diagnostic ordering can differ.

For a cached rerun set RQ3_CACHE to an absolute folder containing P1.tar.gz through P4.tar.gz, con.zip and the tools/ downloads named in [prepare.py](scripts/prepare.py). An existing pair of environments may be selected by setting both RQ3_PYTHON to the absolute Python 3.13 executable and RQ3_CHECKOV to the absolute Python 3.12 Checkov environment directory. The verification rerun used these options. The GitLab CI pipeline does not launch this experiment automatically.
