"""Run every case against the sealed peers, then against one broken copy per case."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
RUNS = [
    ("lost-first-receipt", "agent"), ("lost-first-receipt", "host"),
    ("stop-before-work", "agent"), ("stop-before-work", "host"),
    ("duplicate-and-changed-submission", "agent"),
]
# (case, broken role, file, original text, replacement, what the defect does)
DEFECTS = [
    ("lost-first-receipt", "agent", "domain.py",
     'order["invocations"] = 1\n                order["dueMs"]',
     'order["invocations"] = 2\n                order["dueMs"]', "the worker runs twice"),
    ("lost-first-receipt", "host", "pap_host.py",
     'queries.append(("work.status", work_target(record)))', "pass",
     "no status query after reconnect"),
    ("stop-before-work", "agent", "domain.py",
     'if slot.get("tombstone") and kind == "chat.send":', "if False:",
     "the late submission ignores the stop"),
    ("stop-before-work", "host", "pap_host.py",
     'record["submission"] = "stopped"\n            if operation == "input.prepare":',
     'record["submission"] = "uncertain"\n            if operation == "input.prepare":',
     "the stop leaves the request unresolved"),
    ("duplicate-and-changed-submission", "agent", "domain.py",
     'if "order" not in slot:', "if True:", "a duplicate creates a second order"),
]


def run(case, role, source=None):
    program = f"'{sys.executable}' -B '{HERE / f'sealed_{role}.py'}'"
    if source:
        program += f" --source '{source}'"
    done = subprocess.run(
        [sys.executable, "-B", str(HERE / "peer.py"), case, "--testing", role, "--program", program],
        capture_output=True, text=True, timeout=60,
    )
    return done.returncode, done.stdout.strip()


def run_broken(defect):
    case, role, name, original, replacement, meaning = defect
    with tempfile.TemporaryDirectory(prefix="pap-defect-") as directory:
        copy = Path(directory) / role
        shutil.copytree(HERE.parent / role, copy)
        text = (copy / name).read_text()
        if text.count(original) != 1:
            return 1, f"ERROR the defect text for {case} ({role}) no longer matches {name}"
        (copy / name).write_text(text.replace(original, replacement))
        status, output = run(case, role, copy)
    caught = status == 1 and output.startswith("FAIL")
    return int(not caught), f"{'caught' if caught else 'MISSED'}: {meaning}: {output}"


def main():
    with ThreadPoolExecutor() as pool:
        results = [*pool.map(lambda each: run(*each), RUNS), *pool.map(run_broken, DEFECTS)]
    for _, output in results:
        print(output)
    return int(any(status for status, _ in results))


if __name__ == "__main__":
    sys.exit(main())
