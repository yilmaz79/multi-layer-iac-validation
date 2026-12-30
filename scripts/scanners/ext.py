import os
import subprocess as sp, shutil, json, yaml
from pathlib import Path as P


def cmd(args, path):
    a = sp.run(args, capture_output=True)
    path.write_bytes(a.stdout)
    path.with_suffix(".err").write_bytes(a.stderr)
    return a.returncode


for d in sorted(P("cases").glob("*/*")):
    p, k = d.parts[1:]
    r = d / "repo"
    if k.endswith("compose"):
        continue
    conf = yaml.safe_load(
        open(
            os.environ["IACVAL_ROOT"]
            + "/targets/"
            + ["voting-app", "petclinic", "aks-store", "online-boutique"][int(p[1]) - 1]
            + ".yaml"
        )
    )
    if "dockerfile" in k or k.startswith(("B", "M00")):
        for j, f in enumerate(conf["dockerfiles"]):
            dest = P("inputs/df") / p / k / str(j) / "Dockerfile"
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(r / f, dest)
    if p == "P2" or "dockerfile" in k:
        continue
    target = P("inputs/k8") / p / k
    target.mkdir(parents=True, exist_ok=True)
    if p == "P1":
        for f in (r / "k8s-specifications").glob("*.yaml"):
            shutil.copyfile(f, target / f.name)
    elif p == "P4":
        shutil.copyfile(
            r / "release/kubernetes-manifests.yaml", target / "release.yaml"
        )
    else:
        if cmd(
            ["kubectl", "kustomize", r / "kustomize/overlays/dev"],
            target / "overlay.yaml",
        ):
            print("render error", p, k)
            continue
    cmd(["kube-linter", "lint", target, "--format", "json"], d / "lint.json")
