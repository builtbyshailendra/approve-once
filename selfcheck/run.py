"""Test the grader itself: correct designs must pass, wrong fixes must fail for the right reason.

    python selfcheck/run.py                  every case
    python selfcheck/run.py fail.file-lock   one case, or several

Needs Docker, git and Python 3.11+. Uses the same image and test script as Harbor.
"""
import json
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
TASK = HERE.parent / "task"
IMAGE = "approve-once-grader"


def grade(kind: str, name: str) -> tuple[str, set[str], set[str]]:
    """The reward, and the names of the tests that passed and failed."""
    with tempfile.TemporaryDirectory() as folder:
        app, logs = Path(folder, "app"), Path(folder, "logs")
        shutil.copytree(TASK / "environment/app", app)
        logs.mkdir()
        if name == "reference-solution":
            shutil.copy(TASK / "solution/service.py", app / "approvals/service.py")
        elif name != "unchanged":
            subprocess.run(["git", "apply", str(HERE / kind / f"{name}.patch")], cwd=app, check=True)
        # Copied in, not mounted, so the grader never changes files on this machine.
        box = subprocess.check_output(["docker", "create", "--network", "none", IMAGE, "bash", "/tests/test.sh"], text=True).strip()
        try:
            subprocess.run(["docker", "cp", "-q", str(app / "approvals"), f"{box}:/app/approvals"], check=True)
            subprocess.run(["docker", "start", "-a", box], capture_output=True)
            subprocess.run(["docker", "cp", "-q", f"{box}:/logs/verifier/.", str(logs)], check=True)
        finally:
            subprocess.run(["docker", "rm", "-f", box], capture_output=True)
        reward = (logs / "reward.txt").read_text().strip()
        report = logs / "ctrf.json"
        tests = json.loads(report.read_text())["results"]["tests"] if report.exists() else []

    def named(status: str) -> set[str]:
        return {t["name"].split("::")[-1].split("[")[0] for t in tests if t["status"] == status}

    return reward, named("passed"), named("failed")


def main() -> int:
    cases = tomllib.loads((HERE / "cases.toml").read_text())
    todo = [("pass", "reference-solution", {}), ("fail", "unchanged", {"caught_by": ["test_many_people_approving_at_once"]})]
    todo += [(kind, name, case) for kind in ("pass", "fail") for name, case in cases[kind].items()]
    if wanted := set(sys.argv[1:]):
        todo = [t for t in todo if f"{t[0]}.{t[1]}" in wanted]
    listed, on_disk = ({f"{k}/{n}" for k in ("pass", "fail") for n in cases[k]},
                       {f"{p.parent.name}/{p.stem}" for p in HERE.glob("*/*.patch")})
    assert listed == on_disk, f"cases.toml and the patches differ: {listed ^ on_disk}"

    subprocess.run(["docker", "build", "-q", "-t", IMAGE, str(TASK / "tests")], check=True, stdout=subprocess.DEVNULL)
    wrong = 0
    for kind, name, case in todo:
        reward, passed, failed = grade(kind, name)
        missed = set(case.get("caught_by", [])) - failed
        good = (reward == "1" and passed and not failed) if kind == "pass" else (reward == "0" and not missed)
        wrong += not good
        print(f"{'ok  ' if good else 'BAD '} {kind}.{name:<22} reward {reward}  "
              + (f"failed: {', '.join(sorted(failed)) or 'nothing'}" if kind == "fail" or failed else f"{len(passed)} tests passed"), flush=True)
    print(f"\n{len(todo) - wrong} of {len(todo)} cases behaved as expected")
    return 1 if wrong or not todo else 0


if __name__ == "__main__":
    sys.exit(main())
