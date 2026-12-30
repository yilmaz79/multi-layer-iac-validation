from pathlib import Path as P
import subprocess, json, concurrent.futures

P("schemas").mkdir(exist_ok=True)


def run(d):
    p, k = d.parts[2:]
    tool = d.parts[1]
    files = list(d.rglob("Dockerfile" if tool == "df" else "*.yaml"))
    if not files or sum(f.stat().st_size for f in files) == 0:
        return
    cmd = (
        ["hadolint", "--format", "json", "--no-fail"]
        if tool == "df"
        else ["kubeconform", "-output", "json", "-summary", "-cache", "schemas"]
    )
    a = subprocess.run(cmd + files, capture_output=True, timeout=80)
    (P("cases") / p / k / (tool + ".json")).write_bytes(a.stdout)
    if a.stderr:
        (P("cases") / p / k / (tool + ".err")).write_bytes(a.stderr)


with concurrent.futures.ThreadPoolExecutor(5) as ex:
    list(ex.map(run, sorted(P("inputs").glob("*/*/*"))))
