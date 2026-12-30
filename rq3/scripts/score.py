import collections, csv
import json
from pathlib import Path as P
from evaluation.analysis import Baseline, detections


def report(d):
    files = list((d / "out").glob("*.json"))
    assert len(files) == 1
    return json.loads(files[0].read_text())


data = json.load(open("compact.json"))
C = collections.Counter
rows = []
controls = []
for p in sorted(P("cases").glob("*")):
    b = Baseline()
    for d in p.glob("B*"):
        b.add(report(d))
    assert b.runs == 3 and not b.flaky()
    for d in sorted(p.glob("M*")):
        r = report(d)
        det = detections(r, b)
        for z in det:
            assert b.outcomes.get(z.node_id) in [{"passed"}, {"failed"}]
        if "M00" in d.name:
            assert not det
            controls.append(str(d))
            continue
        op, q = d.name.split("-")
        row = dict(
            project=p.name, mutant=d.name, **json.load((d / "change.json").open())
        )
        for l in ["static", "structural"]:
            row[l] = int(any(z.layer == l for z in det))
            row[l + "_rules"] = " ".join(
                sorted(
                    {j for z in det if z.layer == l for j in z.rules or (z.node_id,)}
                )
            )
        row["S4"] = int(bool(det))
        row["S7"] = "NR"
        scope = q != "compose" and row["category"] != "syntax"
        row["cohort"] = (
            "K8s" if scope and q == "kubernetes" else "DF" if scope else "outside"
        )

        def diff(t):
            def read(k):
                return C(data.get("/".join((t, p.name, k)), []))

            base = read("B1")
            assert base == read("B2") == read("B3") == read("M00-yaml")
            return sorted((read(d.name) - base).keys())

        ev = []
        for tool in [
            "Hadolint",
            "Kubeconform",
            "KubeLinter",
            "Checkov",
            "Trivy",
            "ConShifu",
        ]:
            row[tool] = "NA"
        if scope:
            typ = "df" if q == "dockerfile" else "k8"
            for key, name in [("ck", "Checkov"), ("tr", "Trivy"), ("kl", "KubeLinter")]:
                if key == "kl" and typ == "df":
                    continue
                a = diff(key + typ)
                row[name] = int(bool(a))
                ev += a
            if typ == "df":

                def hd(f):
                    return C(
                        (a["code"], a["level"], a["file"].split("/")[-2])
                        for a in json.load(f.open())
                    )

                new = hd(d / "df.json") - hd(p / "B1/df.json")
                row["Hadolint"] = int(any(a[1] == "error" for a in new))
                ev += [" ".join(z) for z in new]
            else:
                test = json.load((d / "k8.json").open())["summary"]
                assert test["valid"] and not test["errors"]
                row["Kubeconform"] = int(bool(test["invalid"]))
                con = json.load(
                    (P("inputs/k8") / p.name / d.name / "con.result").open()
                )
                base = json.loads(
                    (P("inputs/k8") / p.name / "B1" / "con.result").read_text()
                )
                assert con[3] and base[3]
                row["ConShifu"] = int(any(x > y for x, y in zip(con[:3], base[:3])))
        row["Union"] = (
            int(
                any(
                    row[t] == 1
                    for t in [
                        "Hadolint",
                        "Kubeconform",
                        "KubeLinter",
                        "Checkov",
                        "Trivy",
                        "ConShifu",
                    ]
                )
            )
            if scope
            else "NA"
        )
        row["signals"] = " | ".join(ev)
        rows.append(row)
assert len(rows) == 67 and len(controls) == 4
for k in ["DF", "K8s", "both", "all", "P1", "P2", "P3", "P4"]:
    sub = [
        z
        for z in rows
        if k in [z["project"], z["cohort"], "all"]
        or (k == "both" and z["cohort"] != "outside")
    ]
    print(
        k,
        len(sub),
        *[
            sum(z[f] == 1 for z in sub)
            for f in [
                "static",
                "structural",
                "S4",
                "KubeLinter",
                "Checkov",
                "Trivy",
                "Union",
            ]
        ],
        C((z["S4"], z["Union"]) for z in sub)
    )
json.dump(rows, open("results.json", "w"), indent=1)
with open("results.tsv", "w") as f:
    w = csv.DictWriter(f, fieldnames=rows[0], delimiter="\t")
    w.writeheader()
    w.writerows(rows)
