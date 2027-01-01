"""Grade the same stored answers with the old grader and the new one, a few times each.

    python attribution/grade.py              every answer, both graders, 3 times each
    python attribution/grade.py --no-build   use the grader image already on this machine

Needs Docker, git and Python 3.11+. Each run is one answer in one fresh container with no network, exactly as
selfcheck/run.py grades, except that the new grader's test file is copied over the old one first. Everything each
run left behind goes to attribution/results/runs.json, which attribute.py reads.
"""
import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "selfcheck"))
import run as selfcheck  # noqa: E402  (the same service build and image as the self-check)

OUT = HERE / "results/runs.json"
GRADERS = {"old": ROOT / "task/tests/test_outputs.py", "new": HERE / "rubric-v2/test_outputs.py"}
# The answers, as they were stored. MiniCPM5 left the code as it was (exam/results/2026-12-31/results.json lists
# the same failures as the starting code), so its answer is the starting code. gpt-oss-20b is graded twice under
# two names: two identical answers must not show a difference between models. The reference solution checks that
# the new grader can be passed at all.
ANSWERS = {
    "MiniCPM5-15B-A2.5B": "unchanged",
    "gpt-oss-20b": "model/gpt-oss-20b",
    "gpt-oss-20b, graded again": "model/gpt-oss-20b",
    "reference solution": "reference-solution",
}


def build(source: str, app: Path) -> None:
    kind, _, name = source.rpartition("/")
    if kind == "model":
        selfcheck.build("pass", "unchanged", app)
        subprocess.run(["git", "apply", "--whitespace=nowarn", str(ROOT / f"exam/results/2026-12-31/{name}.diff")],
                       cwd=app, check=True)
    else:
        selfcheck.build("pass", name, app)


def fingerprint(folder: Path) -> str:
    """The answer itself: every file that gets graded, by name and content."""
    digest = hashlib.sha256()
    for path in sorted(p for p in folder.rglob("*") if p.is_file() and "__pycache__" not in p.parts):
        digest.update(str(path.relative_to(folder)).encode() + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()[:16]


def one(answer: str, grader: str, repeat: int) -> dict:
    run = {"answer": answer, "grader": grader, "repeat": repeat}
    with tempfile.TemporaryDirectory() as folder:
        app, logs = Path(folder, "app"), Path(folder, "logs")
        build(ANSWERS[answer], app)
        run["answer_sha256"] = fingerprint(app / "approvals")
        logs.mkdir()
        with selfcheck.box(app, "bash", "/tests/test.sh") as name:
            subprocess.run(["docker", "cp", "-q", str(GRADERS[grader]), f"{name}:/tests/test_outputs.py"], check=True)
            began = time.monotonic()
            subprocess.run(["docker", "start", "-a", name], capture_output=True, check=False)
            run["seconds"] = round(time.monotonic() - began, 1)
            subprocess.run(["docker", "cp", "-q", f"{name}:/logs/verifier/.", str(logs)], capture_output=True, check=False)
        report = logs / "ctrf.json"
        run["reward"] = (logs / "reward.txt").read_text().strip() if (logs / "reward.txt").exists() else None
        run["tests"] = ({t["name"].split("::")[-1]: t["status"] for t in json.loads(report.read_text())["results"]["tests"]}
                        if report.exists() else None)
    return run


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--no-build", action="store_true", help="use the grader image already on this machine")
    args = parser.parse_args()
    if not args.no_build:
        selfcheck.build_image()
    runs = []
    # Round by round, so that a slow moment of the machine hits every answer and both graders alike.
    for repeat in range(1, args.repeats + 1):
        for answer in ANSWERS:
            for grader in GRADERS:
                runs.append(one(answer, grader, repeat))
                tests = runs[-1]["tests"] or {}
                print(f"{repeat} {grader:3} {answer:28} {sum(s == 'passed' for s in tests.values()):2} of {len(tests):2}"
                      f"  {runs[-1]['seconds']} s", flush=True)
    OUT.write_text(json.dumps({"machine": {"cpus": __import__("os").cpu_count()}, "runs": runs}, indent=1) + "\n")


if __name__ == "__main__":
    main()
