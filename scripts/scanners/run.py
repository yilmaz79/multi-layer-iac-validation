import os
from pathlib import Path as P
import shutil, subprocess, json, sys, concurrent.futures as cf, dataclasses
from evaluation.catalog import OPERATORS
from evaluation.operators import MutationContext
from iac_validator.config import load_target_config


def job(a):
    p, name, op = a
    cfg = P(os.environ["IACVAL_ROOT"] + "/targets/" + name + ".yaml")
    c, _ = load_target_config(cfg)
    k = op if isinstance(op, str) else op.mutant_id
    d = P("cases") / p / k
    r = d / "repo"
    shutil.copytree(P("src") / p, r, dirs_exist_ok=True)
    if not isinstance(op, str):
        m = op.apply(MutationContext(c, r))
        if not m:
            shutil.rmtree(d)
            return
        (d / "change.json").write_text(
            json.dumps(dict(**dataclasses.asdict(m), category=op.category))
        )
    with open(d / "log", "w") as f:
        subprocess.run(
            [
                sys.executable,
                "-m",
                "iac_validator",
                "--target",
                cfg,
                "--repo-dir",
                r,
                "--layer",
                "static",
                "--layer",
                "structural",
                "--report-dir",
                d / "out",
                "--work-dir",
                P("cache") / p,
            ],
            stdout=f,
            stderr=f,
            timeout=140,
        )
    print(p, k, flush=True)


with cf.ThreadPoolExecutor(5) as pool:
    for ops in [["B1"], ["B2", "B3", *OPERATORS]]:
        list(
            pool.map(
                job,
                [
                    ("P" + str(i), n, o)
                    for i, n in enumerate(
                        ["voting-app", "petclinic", "aks-store", "online-boutique"], 1
                    )
                    for o in ops
                ],
            )
        )
