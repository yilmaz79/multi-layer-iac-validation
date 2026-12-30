from pathlib import Path as P
import json, re, collections

out = collections.defaultdict(list)


def put(t, path, item):
    m = re.search(r"(P[1-4])/([^/]+)/", path)
    if m:
        out[t + "/" + m[1] + "/" + m[2]].append(item)


for q in ["df", "k8"]:
    for a in json.load(open("raw/" + q + ".ck"))["results"]["failed_checks"]:
        put(
            "ck" + q,
            a["file_path"],
            a["check_id"]
            + " "
            + (a["resource"] if q == "k8" else a["file_path"].split("/")[-2]),
        )
    for a in json.load(open("raw/" + q + ".tr"))["Results"]:
        for b in a.get("Misconfigurations") or []:
            put(
                "tr" + q,
                a["Target"],
                b["ID"]
                + " "
                + (
                    b.get("CauseMetadata", {}).get("Resource", "")
                    if q == "k8"
                    else a["Target"].split("/")[-2]
                ),
            )
for f in P("cases").glob("*/*/lint.json"):
    for a in json.load(f.open())["Reports"] or []:
        put("klk8", str(f), a["Check"] + " " + a["Object"]["K8sObject"]["Name"])
json.dump(out, open("compact.json", "w"))
for k, l in sorted(out.items()):
    t, p, m = k.split("/")
    if m.startswith("B"):
        continue
    diff = collections.Counter(l) - collections.Counter(out[t + "/" + p + "/B1"])
    if diff:
        print(k, len(diff), list(diff)[:3])
