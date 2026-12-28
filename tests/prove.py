"""Runs the installed program in a container against the shop, at the real pace.

Every fault has to be found, the repaired shop has to be clean, and the shop has to hold what it
held before. Needs Docker and takes about six minutes.
"""

import json
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from tests.expected import EXPECTED, INITIAL

ROOT = Path(__file__).parent.parent
IMAGE = "whoreaches-lab"
STATE = (
    "import urllib.request as u; print(u.urlopen('http://127.0.0.1:8000/_state').read().decode())"
)
SCRIPT = """
export ANN_TOKEN=$(python -c 'import secrets; print(secrets.token_urlsafe(18))')
export BOB_TOKEN=$(python -c 'import secrets; print(secrets.token_urlsafe(18))')
export CLEO_TOKEN=$(python -c 'import secrets; print(secrets.token_urlsafe(18))')
export SAM_TOKEN=$(python -c 'import secrets; print(secrets.token_urlsafe(18))')
export ROOT_TOKEN=$(python -c 'import secrets; print(secrets.token_urlsafe(18))')
export API_TOKEN_ANN=$ANN_TOKEN API_TOKEN_BOB=$BOB_TOKEN API_TOKEN_CLEO=$CLEO_TOKEN
export API_TOKEN_SAM=$SAM_TOKEN API_TOKEN_ROOT=$ROOT_TOKEN
for faults in all none; do
  python -m tests.shop --faults $faults --port 8000 &
  server=$!
  python -c 'import time; time.sleep(1)'
  whoreaches run --plan /lab/shop.toml --changes --json > /tmp/$faults.json
  echo "$faults $?" >> /tmp/codes
  python -c "$STATE" > /tmp/$faults.state
  kill $server
  wait $server
done
python - <<'PYTHON'
import json

def load(name):
    return json.load(open(f"/tmp/{name}.json"))

print(json.dumps({
    "codes": open("/tmp/codes").read().split(),
    "all": load("all"),
    "none": load("none"),
    "states": [open("/tmp/all.state").read(), open("/tmp/none.state").read()],
}))
PYTHON
"""


def docker(*args: str) -> str:
    return subprocess.run(["docker", *args], check=True, stdout=subprocess.PIPE, text=True).stdout


def main() -> int:
    shutil.rmtree(ROOT / "dist", ignore_errors=True)
    subprocess.run(["uv", "build", "--wheel", "--no-sources"], check=True, cwd=ROOT)
    docker(
        "build", "--quiet", "--tag", IMAGE, "--file", str(ROOT / "tests/lab/Dockerfile"), str(ROOT)
    )
    out = docker(
        "run",
        "--rm",
        "--init",
        "--cpus",
        "1",
        "--memory",
        "512m",
        "--pids-limit",
        "200",
        IMAGE,
        "sh",
        "-c",
        f"STATE={shlex.quote(STATE)}\n{SCRIPT}",
    )
    result = json.loads(out.splitlines()[-1])
    faulty, clean = result["all"], result["none"]
    problems = []
    if result["codes"] != ["all", "1", "none", "0"]:
        problems.append(f"exit codes were {result['codes']}")
    found = {(item["operation"], item["reader"]) for item in faulty["findings"]}
    expected = {(op, name) for op, readers in EXPECTED.values() for name in readers}
    problems += [f"not found: {item}" for item in sorted(expected - found)]
    places = {op for op, _ in expected}
    problems += [f"found where nothing is wrong: {i}" for i in sorted(found) if i[0] not in places]
    if clean["findings"]:
        problems.append(f"the repaired shop has {len(clean['findings'])} findings")
    untested = [
        (op["request"], role)
        for op in clean["operations"]
        for role, cell in op["cells"].items()
        if cell["state"] != "ok"
    ]
    if untested:
        problems.append(f"the repaired shop has cells that are not fine: {untested}")
    for state in result["states"]:
        counts = json.loads(state)
        if {key: counts[key] for key in INITIAL} != INITIAL:
            problems.append(f"the shop holds {counts} afterwards")
    requests = clean["requests"], faulty["requests"]
    for problem in problems:
        sys.stderr.write(f"prove: {problem}\n")
    sys.stdout.write(f"{len(found)} of {len(expected)} faulty places found, requests {requests}\n")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
