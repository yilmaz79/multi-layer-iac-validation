"""Download pinned sources and Linux x86_64 binaries or read a local archive cache."""

from pathlib import Path as P
import hashlib, subprocess, tarfile, shutil, zipfile, os

here = P(__file__).resolve().parent
hashes = {
    line[66:]: line[:64]
    for line in (here.parents[1] / "study" / "versions.txt").read_text().splitlines()
    if len(line) > 66
}
cache = os.environ.get("IACVAL_CACHE")


def verify(f):
    if hashlib.sha256(P(f).read_bytes()).hexdigest() != hashes[str(f)]:
        raise ValueError("Unexpected SHA-256: " + str(f))


def fetch(name, url):
    if cache and (P(cache) / name).is_file():
        shutil.copyfile(P(cache) / name, name)
    else:
        subprocess.run(
            ["curl", "-fsSL", "--retry", "2", "--max-time", "240", url, "-o", name],
            check=True,
        )
    verify(name)


P("tools").mkdir()
for name, url, entry in [
    (
        "hadolint",
        "https://github.com/hadolint/hadolint/releases/download/v2.15.1/hadolint-linux-x86_64",
        None,
    ),
    (
        "kube.tgz",
        "https://github.com/yannh/kubeconform/releases/download/v0.8.0/kubeconform-linux-amd64.tar.gz",
        "kubeconform",
    ),
    (
        "lint.tgz",
        "https://github.com/stackrox/kube-linter/releases/download/v0.7.6/kube-linter-linux.tar.gz",
        "kube-linter",
    ),
    (
        "trivy.tgz",
        "https://github.com/aquasecurity/trivy/releases/download/v0.77.0/trivy_0.77.0_Linux-64bit.tar.gz",
        "trivy",
    ),
    (
        "helm.tgz",
        "https://get.helm.sh/helm-v3.17.3-linux-amd64.tar.gz",
        "linux-amd64/helm",
    ),
    ("kubectl", "https://dl.k8s.io/release/v1.32.3/bin/linux/amd64/kubectl", None),
    (
        "docker-compose",
        "https://github.com/docker/compose/releases/download/v5.8.1/docker-compose-linux-x86_64",
        None,
    ),
]:
    f = "tools/" + name
    fetch(f, url)
    if entry:
        with tarfile.open(f) as z:
            f = "tools/" + P(entry).name
            P(f).write_bytes(z.extractfile(entry).read())
        verify(f)
    P(f).chmod(0o755)
shutil.copyfile(here / "docker", "tools/docker")
P("tools/docker").chmod(0o755)
for line in (here.parents[1] / "study" / "projects.tsv").read_text().splitlines()[1:]:
    key, repo, sha = line.split()
    f = key + ".tar.gz"
    fetch(f, "https://codeload.github.com/" + repo + "/tar.gz/" + sha)
    with tarfile.open(f) as z:
        z.extractall("source", filter="data")
    d = P("src") / key
    d.parent.mkdir(exist_ok=True)
    next(P("source").iterdir()).rename(d)
fetch("con.zip", "https://api.figshare.com/v2/file/download/49235419")
with zipfile.ZipFile("con.zip") as z:
    P("code.zip").write_bytes(
        z.read(next(n for n in z.namelist() if n.endswith("/Con-Shifu-Code.zip")))
    )
verify("code.zip")
with zipfile.ZipFile("code.zip") as z:
    z.extractall()
