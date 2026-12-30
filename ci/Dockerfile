# syntax=docker/dockerfile:1
# CI image of the IaC validator: the validator and the pinned command line tools it calls
# (docker CLI with the compose and buildx plugins, kind, kubectl, helm, hadolint, kubeconform).
# The runtime layer needs a Docker daemon: in GitLab CI the docker:dind service (see .gitlab-ci.yml).
#
# Build from the repository root:  docker build -f ci/Dockerfile -t iac-validator-ci .
# Every download is pinned by version and sha256; only linux/amd64 is built.

ARG PYTHON_IMAGE=python:3.13-slim-trixie@sha256:608ead88b4be5e5f73e861b3fc7cc07076c9565a907051140a252e4d7be36534
ARG DOCKER_CLI_IMAGE=docker:29.10.1-cli@sha256:960ff7847fdf81be967b26b92fb38d89a2c887452d9c4e235e82b39737183967

FROM ${DOCKER_CLI_IMAGE} AS docker-cli

# Downloads the tool binaries; ADD --checksum fails the build when a file does not match
FROM ${PYTHON_IMAGE} AS tools
ARG KIND_VERSION=v0.33.0
ARG KIND_SHA256=aee6151561422756b764a4ae28e7f44cda5af5a9eead3cc9985112b1de8d8e0d
ARG KUBECTL_VERSION=v1.37.3
ARG KUBECTL_SHA256=9a1b55af2795b25dd288dbef62387db9b5530087ab918d28c6ad067f2e3cb07c
ARG HELM_VERSION=v4.3.2
ARG HELM_SHA256=d1c0278d46beab79582d7e50f5b3dc206944ba8e577cde618513fd07daa53983
ARG HADOLINT_VERSION=v2.15.1
ARG HADOLINT_SHA256=c7187db94eeeeca956519a6af171adc31453941a1e777961f6e680f697c8c507
ARG KUBECONFORM_VERSION=v0.8.0
ARG KUBECONFORM_SHA256=9bc2bffbf71f261128533edaf912153948b7ff238f9a531ae6d34466ec287883
ADD --checksum=sha256:${KIND_SHA256} \
    https://github.com/kubernetes-sigs/kind/releases/download/${KIND_VERSION}/kind-linux-amd64 /tools/kind
ADD --checksum=sha256:${KUBECTL_SHA256} \
    https://dl.k8s.io/release/${KUBECTL_VERSION}/bin/linux/amd64/kubectl /tools/kubectl
ADD --checksum=sha256:${HADOLINT_SHA256} \
    https://github.com/hadolint/hadolint/releases/download/${HADOLINT_VERSION}/hadolint-linux-x86_64 /tools/hadolint
ADD --checksum=sha256:${HELM_SHA256} \
    https://get.helm.sh/helm-${HELM_VERSION}-linux-amd64.tar.gz /downloads/helm.tar.gz
ADD --checksum=sha256:${KUBECONFORM_SHA256} \
    https://github.com/yannh/kubeconform/releases/download/${KUBECONFORM_VERSION}/kubeconform-linux-amd64.tar.gz \
    /downloads/kubeconform.tar.gz
RUN tar -xzf /downloads/helm.tar.gz -C /tools --strip-components=1 linux-amd64/helm \
    && tar -xzf /downloads/kubeconform.tar.gz -C /tools kubeconform \
    && chmod 0755 /tools/*

# Installs the validator into a virtual environment; poetry install verifies the poetry.lock hashes
FROM ${PYTHON_IMAGE} AS builder
ARG POETRY_VERSION=2.4.1
ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    POETRY_NO_INTERACTION=1 \
    VIRTUAL_ENV=/opt/iac-validator
RUN python -m pip install "poetry==${POETRY_VERSION}" \
    && python -m venv "${VIRTUAL_ENV}"
WORKDIR /src
COPY pyproject.toml poetry.lock poetry.toml README.md ./
RUN poetry install --only main --no-root
COPY iac_validator ./iac_validator
RUN poetry build --format wheel \
    && "${VIRTUAL_ENV}/bin/pip" install --no-deps dist/*.whl

FROM ${PYTHON_IMAGE}
# git clones the target repositories; Debian security updates are preferred over pinned package versions
# hadolint ignore=DL3008
RUN apt-get update \
    && apt-get install --yes --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 1000 iacval
COPY --from=docker-cli /usr/local/bin/docker /usr/local/bin/docker
COPY --from=docker-cli /usr/local/libexec/docker/cli-plugins/ /usr/local/libexec/docker/cli-plugins/
COPY --from=tools /tools/ /usr/local/bin/
COPY --from=builder /opt/iac-validator /opt/iac-validator
ENV PATH=/opt/iac-validator/bin:${PATH} \
    PYTHONUNBUFFERED=1
USER 1000
WORKDIR /home/iacval
# A CI job image runs commands and serves nothing to check
HEALTHCHECK NONE
CMD ["iac-validator", "--help"]
