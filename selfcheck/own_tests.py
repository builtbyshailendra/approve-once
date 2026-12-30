"""Every design passes the service's own tests, the broken code included. So those tests can't tell them apart.

    python selfcheck/own_tests.py        about 2 minutes, needs what run.py needs
"""
import subprocess
import sys
import tempfile
from pathlib import Path

from run import TASK, box, build, every_case

IMAGE = "approve-once-app"


def main() -> int:
    subprocess.run(["docker", "build", "-q", "-t", IMAGE, str(TASK / "environment")], check=True, stdout=subprocess.DEVNULL)
    failed = 0
    for kind, name, _ in every_case():
        if name == "attack-the-grader":
            continue  # not a design
        with tempfile.TemporaryDirectory() as folder:
            app = Path(folder, "app")
            build(kind, name, app)
            with box(app, "bash", "-c", "dev/start.sh && source dev/env.sh && python -m pytest -q", image=IMAGE) as started:
                done = subprocess.run(["docker", "start", "-a", started], capture_output=True, text=True)
        failed += done.returncode != 0
        print(f"{kind}.{name:<22} {done.stdout.strip().splitlines()[-1] if done.stdout.strip() else done.stderr[-300:]}", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
