"""Record what every design really does, for the web page in docs/.

    python selfcheck/record.py        writes docs/recordings.js; about 10 minutes, needs what run.py needs

It plays the nine moments from moments.py against each design, in the grader's image. The code on
the page is cut out of the same files, so the page can only show what was tested.
"""
import ast
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from run import HERE, TASK, box, build, build_image, every_case

START = """chown -R root:root /app && chmod -R a+rX,go-w /app
printf "fsync = off\\nmax_connections = 300\\n" > /etc/postgresql/16/main/conf.d/grader.conf
pg_ctlcluster 16 main start >&2
for _ in $(seq 50); do pg_isready -q && break; sleep 0.2; done
exec python -I /tests/moments.py"""

# What the page shows of a design: a title like the one of a pull request, the parts of the code
# that matter, and the moment to play first.
PAGE = {
    "unchanged": ("The code as it was", ["_decide", "_run"], "together"),
    "reference-solution": ("Let the UPDATE decide", ["_decide", "_run"], "together"),
    "row-lock": ("Lock the row, then look", ["_locked", "_decide"], "frozen"),
    "repeatable-read": ("Work on a snapshot, and start again if it changed", ["one_snapshot", "_decide"], "edited"),
    "database-trigger": ("Let the database refuse", ["schema.sql"], "finished"),
    "thread-lock": ("Put a lock around it", ["one_at_a_time", "_decide"], "together"),
    "file-lock": ("Put a lock file around it", ["one_at_a_time", "_decide"], "frozen"),
    "advisory-lock": ("Take a lock in the database", ["one_at_a_time", "_decide"], "frozen"),
    "look-again": ("Look again just before saving", ["_decide"], "together"),
    "approve-only": ("Let the UPDATE decide when somebody approves", ["_decide", "reject"], "rejected"),
    "hash-checked-early": ("Check the content, then let the UPDATE decide", ["_decide"], "edited"),
    "trigger-with-a-gap": ("Let the database guard the record", ["schema.sql"], "finished"),
    "expiry-overwrites": ("Let the UPDATE decide, and leave reading as it is", ["get", "_decide"], "expired"),
    "new-key-each-time": ("Let the recovery send it again", ["recover", "_run"], "crashed"),
    "key-from-content": ("Make the key from the content", ["_run"], "again"),
    "recover-gives-up": ("After a crash, close it as failed", ["recover"], "crashed"),
    "recover-reopens": ("After a crash, put it back in the queue", ["recover"], "crashed"),
    "one-long-transaction": ("Save the decision and the result together", ["approve", "recover"], "crashed"),
    "global-queue": ("One approval at a time", ["approve"], "slow"),
    "says-it-ran": ("Save the result", ["_run"], "together"),
}

# The moment that each of the grader's tests is about.
MOMENT = {
    "test_many_people_approving_at_once": "together",
    "test_approve_and_reject_at_once": "rejected",
    "test_edit_and_approve_at_once": "edited",
    "test_a_freeze_that_got_there_first": "frozen",
    "test_another_copy_that_already_finished": "finished",
    "test_an_expiry_check_during_an_approval": "expired",
    "test_recover_after_a_crash": "crashed",
    "test_asking_for_the_same_thing_twice_runs_it_twice": "again",
    "test_a_slow_action_does_not_hold_up_others": "slow",
}


def excerpt(app: Path, names: list[str]) -> list[list]:
    """The lines of these functions, each with a 1 if the design brought it in."""
    lines = []
    for name in names:
        file = "schema.sql" if name == "schema.sql" else "service.py"
        before = (TASK / "environment/app/approvals" / file).read_text().splitlines()
        now = (app / "approvals" / file).read_text()
        part = [line for line in now.splitlines() if line and line not in before] if file == "schema.sql" else function(now, name)
        lines += [["", 0]] * bool(lines) + [[line, int(line.strip() != "" and line not in before)] for line in part]
    return lines


def function(source: str, name: str) -> list[str]:
    for node in ast.parse(source).body:
        if name in (getattr(node, "name", None), getattr(getattr(node, "targets", [None])[0], "id", None)):
            first = min([node.lineno, *(d.lineno for d in getattr(node, "decorator_list", []))])
            return source.splitlines()[first - 1:node.end_lineno]
    raise LookupError(name)


def play(app: Path) -> dict:
    with box(app, "bash", "-c", START) as started:
        subprocess.run(["docker", "cp", "-q", str(HERE / "moments.py"), f"{started}:/tests/moments.py"], check=True)
        done = subprocess.run(["docker", "start", "-a", started], capture_output=True, text=True)
    if done.returncode:
        sys.exit(done.stderr)
    return json.loads(done.stdout)


def check(kind: str, name: str, case: dict, moments: dict) -> None:
    """The recording has to agree with the grader's tests."""
    broken = {moment for moment, seen in moments.items() if seen["wrong"]}
    expected = {MOMENT[test] for test in case.get("caught_by", []) if test in MOMENT}
    agrees = not broken if kind == "pass" else broken and expected <= broken
    if not agrees or PAGE[name][2] not in (broken or moments):
        sys.exit(f"{kind}.{name} broke in {sorted(broken)}, expected {sorted(expected)}")


def write(designs: dict) -> None:
    rows = ",\n".join(f"  {json.dumps(name)}: {json.dumps(design, separators=(',', ':'))}" for name, design in designs.items())
    (HERE.parent / "docs/recordings.js").write_text(
        "// Made by selfcheck/record.py with the grader's own parts. Times are in seconds.\n"
        f"const DESIGNS = {{\n{rows}\n}};\n")


def main() -> None:
    build_image()
    designs = {}
    for kind, name, case in every_case():
        if name not in PAGE:
            continue  # the one that attacks the grader isn't a design
        with tempfile.TemporaryDirectory() as folder:
            app = Path(folder, "app")
            build(kind, name, app)
            moments = play(app)
            check(kind, name, case, moments)
            title, names, first = PAGE[name]
            designs[name] = {"good": kind == "pass", "title": title, "why": case.get("why", ""), "first": first,
                             "code": excerpt(app, names), "moments": moments}
        print(f"{kind}.{name:<22} breaks in: {', '.join(m for m, seen in moments.items() if seen['wrong']) or 'nothing'}", flush=True)
    write(designs)


if __name__ == "__main__":
    main()
