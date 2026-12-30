"""Check study summaries and reconstruct tool results from recorded diagnostics."""

import argparse, csv, io, json, zipfile, re
from pathlib import Path
from collections import Counter, defaultdict

HERE = Path(__file__).resolve().parents[1] / "study"
TOOLS = ["Hadolint", "Kubeconform", "KubeLinter", "Checkov", "Trivy", "ConShifu"]
args = argparse.ArgumentParser(description=__doc__)
args.add_argument("--archive", type=Path, default=HERE / "evidence.zip")
args.add_argument("--out", type=Path, help="Optional folder for reconstructed tables")
options = args.parse_args()


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


# Verify the published aggregates before scoring individual cases.
def verify_study():
    import hashlib

    for line in (HERE / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        digest, name = line.split("  ", 1)
        check(hashlib.sha256((HERE / name).read_bytes()).hexdigest() == digest, name)

    def records(name):
        with (HERE / name).open(encoding="utf-8", newline="") as stream:
            return list(csv.DictReader(stream))

    categories = records("detection.csv")
    totals = [tuple(map(int, row["Detected/Total"].split("/"))) for row in categories[:-2]]
    found, size = map(sum, zip(*totals))
    check(categories[-2]["Detected/Total"] == f"{found}/{size}", "Category totals")
    strategies = records("strategies.csv")
    counts = {r["Strategy"]: int(r["Detected"]) for r in strategies}
    check(counts["S7"] == found and size == 67, "Full strategy")
    for row in strategies:
        n = counts[row["Strategy"]]
        check(n + int(row["Undetected"]) == size, row["Strategy"])
        check(round(100 * n / size, 2) == float(row["MDR (%)"]), "Detection rate")
    for i, layer in enumerate(records("layers.csv"), 1):
        check(int(layer["Detected Mutants"]) == counts[f"S{i}"], "Layer count")
        unique = found - counts[f"S{7-i}"]
        check(int(layer["Uniquely Detected Mutants"]) == unique, "Unique detections")
    for row in records("timing.csv"):
        runtime, total = [float(row[key].split()[0]) for key in ("Runtime (s)", "Total (s)")]
        check(abs(100 * runtime / total - float(row["Runtime share (%)"])) < 0.01,
              "Runtime share for " + row["Project"])
    print("PASS: study checksums, category totals, strategies, layer counts and runtime shares.")


verify_study()
z = zipfile.ZipFile(options.archive)


def read(name):
    return json.loads(z.read(name))


def summary(name):
    obj = read(name)
    check(obj["totals"]["error"] == 0, name)
    return {
        t["node_id"]: (
            t["layer"],
            t["outcome"],
            {
                (x["rule_id"], x["file"], x["message"])
                for x in t["findings"]
                if x["severity"] == "error"
            },
        )
        for t in obj["tests"]
    }


cases = {tuple(f.split("/")[1:3]): summary(f) for f in z.namelist() if "/out/" in f}
check(len(cases) == 83, "Expected 83 framework summaries")
scans = defaultdict(Counter)


def add(name, tag, path, key):
    p, m = re.search(r"(P[1-4])/([^/]+)/", path).groups()
    scans[p, m, name, tag][key] += 1


for tag in ["df", "k8"]:
    for v in read("raw/" + tag + ".ck")["results"]["failed_checks"]:
        path = v["file_path"]
        add(
            "Checkov",
            tag,
            path,
            (v["check_id"], v["resource"] if tag == "k8" else path.split("/")[-2]),
        )
    for v in read("raw/" + tag + ".tr")["Results"]:
        path = v["Target"]
        for item in v["Misconfigurations"]:
            add(
                "Trivy",
                tag,
                path,
                (
                    item["ID"],
                    (
                        item["CauseMetadata"].get("Resource", "")
                        if tag == "k8"
                        else path.split("/")[-2]
                    ),
                ),
            )


def diagnostics(p, m, tag, tool):
    path = f"cases/{p}/{m}/"
    if tool == "Hadolint":
        return Counter(
            (a["code"], a["file"].split("/")[-2])
            for a in read(path + "df.json")
            if a["level"] == "error"
        )
    if tool == "KubeLinter":
        return Counter(
            (a["Check"], a["Object"]["K8sObject"]["Name"])
            for a in read(path + "lint.json")["Reports"]
        )
    if tool == "Kubeconform":
        v = read(path + "k8.json")["summary"]
        check(v["valid"] and not v["errors"], path + " schema failure")
        return Counter(invalid=v["invalid"])
    if tool == "ConShifu":
        v = read(f"inputs/k8/{p}/{m}/con.result")
        check(v[3] > 0, path + " empty ConShifu scan")
        return Counter(dict(enumerate(v[:3])))
    return scans[p, m, tool, tag]


rows = []
for (p, m), tests in sorted(cases.items()):
    if m.startswith("B"):
        continue
    base = [cases[p, "B" + str(i)] for i in range(1, 4)]
    check(
        all(
            {k: v[1] for k, v in b.items()} == {k: v[1] for k, v in base[0].items()}
            for b in base
        ),
        "Unstable baseline " + p,
    )
    rules = defaultdict(set)
    for key, (layer, out, errors) in tests.items():
        if out != "failed":
            continue
        old = [b[key] for b in base]
        new = errors - set.union(*(v[2] for v in old))
        if old[0][1] != "failed" or new:
            rules[layer].update({x[0] for x in new} or {key})
    if m == "M00-yaml":
        check(not rules, p + " negative control")
        continue
    op, typ = m.split("-")
    row = dict(project=p, mutant=m, **read(f"cases/{p}/{m}/change.json"))
    for layer in ["static", "structural"]:
        row[layer] = int(bool(rules.get(layer)))
        row[layer + "_rules"] = " ".join(sorted(rules.get(layer, [])))
    row.update(S4=int(bool(rules)), S7="NR", cohort="outside", Union="NA")
    row.update({t: "NA" for t in TOOLS})
    if typ != "compose" and row["category"] != "syntax":
        tag = "df" if typ == "dockerfile" else "k8"
        row["cohort"] = "DF" if tag == "df" else "K8s"
        for t in TOOLS:
            if tag == "df" and t in ["KubeLinter", "Kubeconform", "ConShifu"]:
                continue
            if tag == "k8" and t == "Hadolint":
                continue
            ref = diagnostics(p, "B1", tag, t)
            for b in ["B2", "B3", "M00-yaml"]:
                check(
                    ref == diagnostics(p, b, tag, t), p + " " + t + " control mismatch"
                )
            row[t] = int(bool(diagnostics(p, m, tag, t) - ref))
        row["Union"] = int(any(row[t] == 1 for t in TOOLS))
    rows.append(row)
z.close()
ref = json.loads((HERE / "results.json").read_text(encoding="utf-8"))
check(len(rows) == len(ref) == 67, "Mutant count")
for r, expected in zip(rows, ref):
    for k, v in r.items():
        check(
            v == expected[k], f"{r['project']} {r['mutant']} {k}: {v} vs {expected[k]}"
        )
tables = {}


def table(name, records):
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerows(records)
    tables[name + ".csv"] = out.getvalue()


cohort = [r for r in rows if r["cohort"] != "outside"]
for r in cohort:
    r["combined"] = max(r["S4"], r["Union"])
scores = [["approach", "applicable", "detected", "MDR_percent"]]
for name in TOOLS + ["Union", "S4", "combined"]:
    x = [r[name] for r in cohort if r[name] != "NA"]
    scores.append([name, len(x), sum(x), f"{100*sum(x)/len(x):.2f}"])
table("tools", scores)
parts = [
    [
        "group",
        "n",
        "S4",
        "external",
        "both",
        "S4_only",
        "external_only",
        "neither",
        "combined",
    ]
]
for name in ["P1", "P2", "P3", "P4", "DF", "K8s", "all"]:
    x = [r for r in cohort if name in (r["project"], r["cohort"], "all")]
    c = Counter((r["S4"], r["Union"]) for r in x)
    parts.append(
        [
            name,
            len(x),
            c[1, 1] + c[1, 0],
            c[1, 1] + c[0, 1],
            c[1, 1],
            c[1, 0],
            c[0, 1],
            c[0, 0],
            len(x) - c[0, 0],
        ]
    )
table("overlap", parts)
check(parts[-1] == ["all", 30, 20, 18, 15, 5, 3, 7, 23], "Unexpected aggregate")
fields = [
    "project",
    "mutant",
    "category",
    "file",
    "static",
    "structural",
    "structural_rules",
    "S4",
    *TOOLS,
    "Union",
    "combined",
]
table("paired_30", [fields] + [[r[k] for k in fields] for r in cohort])
table(
    "excluded_37",
    [["project", "mutant", "reason"]]
    + [
        [
            r["project"],
            r["mutant"],
            "Compose" if r["mutant"].endswith("compose") else "syntax",
        ]
        for r in rows
        if r["cohort"] == "outside"
    ],
)
for name, text in tables.items():
    if options.out:
        options.out.mkdir(exist_ok=True, parents=True)
        (options.out / name).write_bytes(text.encode())
    else:
        check((HERE / name).read_text(encoding="utf-8") == text, "Changed table: " + name)
print(tables["tools.csv"], tables["overlap.csv"], sep="\n")
print("PASS: 83 framework runs, 67 mutants, 30 comparison cases, 37 excluded.")
