"""Grade the same stored repairs on three runners that differ in one limit each.

    python rerun/run.py                     every repair in every profile from protocol.toml
    python rerun/run.py --profile roomy     one profile
    python rerun/run.py --repair unchanged  one repair

Needs Docker, git and Python 3.11+, and builds the same grader image as selfcheck/run.py. Each trial
is one repair in one fresh container with --cpus and --memory from its profile and no network. What
each trial left behind goes to rerun/results/trials.json; rerun/compare.py reads it.
"""
import argparse
import json
import platform
import re
import subprocess
import sys
import tempfile
import time
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "selfcheck"))
import run as selfcheck  # noqa: E402  (the same service build and image as the self-check)

PROTOCOL = tomllib.loads((HERE / "protocol.toml").read_text())
OUT = HERE / "results/trials.json"
# test.sh runs under bash -x, so its own lines say how far it got: the database check, the pytest
# exit code (124 when the 600-second limit stopped it) and the reward.
WRAPPER = 'bash -x /tests/test.sh 2>/logs/trace.txt; pg_isready -q && echo database=up || echo database=down'


def build(repair: str, app: Path) -> None:
    kind, _, name = repair.rpartition("/")
    if kind == "model":
        selfcheck.build("pass", "unchanged", app)
        subprocess.run(["git", "apply", str(ROOT / f"exam/results/2026-12-31/{name}.diff")], cwd=app, check=True)
    else:
        selfcheck.build(kind or "pass", name, app)


def one(repair: str, profile: str) -> dict:
    limits = PROTOCOL["profiles"][profile]
    trial = {"profile": profile, "repair": repair, "cpus": limits["cpus"], "memory": limits["memory"]}
    with tempfile.TemporaryDirectory() as folder:
        app, logs = Path(folder, "app"), Path(folder, "logs")
        build(repair, app)
        logs.mkdir()
        name = subprocess.check_output(
            ["docker", "create", "--network", "none", f"--cpus={limits['cpus']}", f"--memory={limits['memory']}",
             f"--memory-swap={limits['memory']}", selfcheck.IMAGE, "bash", "-c", "mkdir -p /logs && " + WRAPPER],
            text=True).strip()
        try:
            subprocess.run(["docker", "cp", "-q", str(app / "approvals"), f"{name}:/app/approvals"], check=True)
            began = time.monotonic()
            done = subprocess.run(["docker", "start", "-a", name], capture_output=True, text=True)
            trial["seconds"] = round(time.monotonic() - began, 1)
            state = json.loads(subprocess.check_output(["docker", "inspect", "-f", "{{json .State}}", name], text=True))
            trial |= {"exit_code": state["ExitCode"], "oom_killed": state["OOMKilled"]}
            for source, target in (("/logs/verifier/.", logs / "verifier"), ("/logs/trace.txt", logs / "trace.txt")):
                subprocess.run(["docker", "cp", "-q", f"{name}:{source}", str(target)], capture_output=True)
        finally:
            subprocess.run(["docker", "rm", "-f", name], capture_output=True)
        trace = (logs / "trace.txt").read_text(errors="replace") if (logs / "trace.txt").exists() else ""
        pytest_exit = re.search(r"^\+ result=(\d+)$", trace, re.M)
        report = logs / "verifier/ctrf.json"
        reward = logs / "verifier/reward.txt"
        trial |= {
            "steps": {"database_checked": "pg_isready" in trace, "grader_started": "pytest" in trace,
                      "grader_finished": bool(pytest_exit), "report_written": report.exists()},
            "database_started": "database=up" in done.stdout or bool(pytest_exit),
            "pytest_exit": int(pytest_exit[1]) if pytest_exit else None,
            "timed_out": bool(pytest_exit) and pytest_exit[1] == "124",
            "reward": reward.read_text().strip() if reward.exists() else None,
            "tests": [{"name": t["name"], "status": t["status"], "ms": t.get("duration")}
                      for t in json.loads(report.read_text())["results"]["tests"]] if report.exists() else None,
        }
    return trial


def versions() -> dict:
    info = json.loads(subprocess.check_output(["docker", "info", "--format", "{{json .}}"], text=True))
    image = subprocess.check_output(["docker", "image", "inspect", "-f", "{{.Id}}", selfcheck.IMAGE], text=True).strip()
    return {"docker": info.get("ServerVersion"), "kernel": info.get("KernelVersion"), "cgroup": info.get("CgroupVersion"),
            "host_cpus": info.get("NCPU"), "host_memory_gb": round(info.get("MemTotal", 0) / 2**30, 1),
            "arch": platform.machine(), "grader_image": image[:19],
            "grader_requirements": (ROOT / "task/tests/requirements.txt").read_text().split()}


def main() -> int:
    args = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    args.add_argument("--profile", action="append")
    args.add_argument("--repair", action="append")
    args.add_argument("--no-build", action="store_true", help="use the grader image already on this machine")
    args = args.parse_args()
    if not args.no_build:
        selfcheck.build_image()
    profiles = args.profile or list(PROTOCOL["profiles"])
    repairs = args.repair or PROTOCOL["workload"]["repairs"]
    trials = []
    for profile in profiles:
        for repair in repairs:
            t = one(repair, profile)
            scored = sum(x["status"] in ("passed", "failed") for x in t["tests"] or [])
            print(f"{profile:13} {repair:28} exit={t['exit_code']} oom={t['oom_killed']} pytest={t['pytest_exit']} "
                  f"reported={scored} reward={t['reward']} {t['seconds']}s", flush=True)
            trials.append(t)
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps({"versions": versions(), "trials": trials}, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
