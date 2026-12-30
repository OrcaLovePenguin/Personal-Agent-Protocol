"""Run the sealed synthetic Agent under interop/agent against the conversation cases.

The work-path adapter runs the sealed program unchanged; only the records differ.
The sealed Agent admits a reply and answers a later lookup. It pushes no reply
output, does not stop a reply, pause, fail or refuse for capacity, and takes no
transfer, so it declares none of those and their cases are UNSUPPORTED.
"""

import json
from pathlib import Path
import runpy
import subprocess
import sys

WORK_PATH = Path(__file__).resolve().parent.parent / "work_path" / "sealed_agent.py"


def records(source, state):
    """Its ledger keeps one reply per request, so a second generation could not show here."""
    done = subprocess.run([sys.executable, "-B", str(source / "agent.py"), "inspect", "--state", str(state / "agent.db")],
                          capture_output=True, check=True)
    requests = []
    for slots in json.loads(done.stdout)["slots"].values():
        for request, slot in slots.items():
            order = slot.get("order")
            requests.append({"requestId": request,
                             "admissions": int(slot.get("kind") == "reply" and "intent" in slot),
                             "generations": int("reply" in slot),
                             "orders": [order["id"]] if order else [],
                             "executions": order["invocations"] if order else 0})
    return {"requests": requests}


def main():
    if "records" not in sys.argv:
        sys.argv[0] = str(WORK_PATH)
        runpy.run_path(str(WORK_PATH), run_name="__main__")
        return
    options = dict(zip(sys.argv[1:], sys.argv[2:]))
    source = Path(options.get("--source", WORK_PATH.parent.parent / "agent")).resolve()
    print(json.dumps(records(source, Path(options["--state"]))))


if __name__ == "__main__":
    main()
