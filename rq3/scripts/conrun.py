from pathlib import Path as P
import sys, contextlib, json

path = next(P(".").glob("Con*/Con*/impl"))
sys.path.insert(0, str(path))
exec((path / "tool.py").read_text().replace("main('repos-folder-path')", ""))
for d in P("inputs/k8").glob("*/*"):
    with (d / "con.log").open("w") as f, contextlib.redirect_stdout(f):
        try:
            result = analyze_repo(str(d))
        except Exception as e:
            result = str(e)
        (d / "con.result").write_text(json.dumps(result))
