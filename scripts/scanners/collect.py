"""Create a compact, source-free evidence archive from a completed scanner run."""

import hashlib, json, zipfile, re
from pathlib import Path as P


def load(f):
    return json.loads(P(f).read_text(encoding="utf-8"))


def put(f, value):
    text = json.dumps(value, ensure_ascii=False, indent=1).replace(
        str(P.cwd()), "$WORK"
    )
    text = re.sub(r"/home/[^/ ]+/", "$HOME/", text)
    z.writestr(str(f), text)


def pick(x, keys):
    return {k: x[k] for k in keys.split() if k in x}


with zipfile.ZipFile(
    "evidence.zip", "w", compression=zipfile.ZIP_DEFLATED, compresslevel=8
) as z:
    sources = {}
    for f in sorted(P("cases").glob("*/*/out/*.json")):
        report = load(f)
        for t in report["tests"]:
            t.pop("message", None)
        put(f, report)
    for pattern in [
        "cases/*/*/change.json",
        "cases/*/*/df.json",
        "cases/*/*/k8.json",
        "inputs/k8/*/*/con.result",
    ]:
        for f in sorted(P().glob(pattern)):
            put(f, load(f))
    for f in sorted(P("cases").glob("*/*/lint.json")):
        if not f.stat().st_size:
            continue
        reports = load(f)["Reports"] or []
        put(
            f,
            {
                "Reports": [
                    {
                        "Check": a["Check"],
                        "Object": {
                            "K8sObject": pick(
                                a["Object"]["K8sObject"], "Name Kind Namespace"
                            )
                        },
                    }
                    for a in reports
                ]
            },
        )
    for q in ["df", "k8"]:
        for ext in ["ck", "tr"]:
            f = P("raw") / (q + "." + ext)
            sources[str(f)] = hashlib.sha256(f.read_bytes()).hexdigest()
            j = load(f)
            if ext == "ck":
                items = [
                    pick(x, "file_path check_id resource file_line_range")
                    for x in j["results"]["failed_checks"]
                ]
                put(f, dict(summary=j["summary"], results=dict(failed_checks=items)))
            else:
                items = []
                for item in j["Results"]:
                    v = pick(item, "Target Type MisconfSummary")
                    v["Misconfigurations"] = [
                        dict(
                            ID=a["ID"],
                            CauseMetadata=pick(
                                a.get("CauseMetadata") or {},
                                "Resource StartLine EndLine",
                            ),
                        )
                        for a in item.get("Misconfigurations") or []
                    ]
                    items.append(v)
                put(f, dict(Results=items))
            del j
    put("original-export-sha256.json", sources)
    put(
        "external-input-sha256.json",
        {
            str(f): hashlib.sha256(f.read_bytes()).hexdigest()
            for f in sorted(P("inputs").rglob("*"))
            if f.name == "Dockerfile" or f.suffix == ".yaml"
        },
    )
    for f in P("inputs/k8").glob("*/*/overlay.err"):
        if f.stat().st_size:
            put(str(f) + ".json", f.read_text())
