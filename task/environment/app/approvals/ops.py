"""Client for the ops API, which carries out approved actions."""
import json
import os
import urllib.request


def run(tool: str, args: dict, key: str) -> tuple[bool, str]:
    """Ask the ops API to run an action. Returns (did it work, what it said)."""
    request = urllib.request.Request(
        os.environ["OPS_URL"] + "/run",
        data=json.dumps({"tool": tool, "args": args}).encode(),
        headers={"Content-Type": "application/json", "Idempotency-Key": key},
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        answer = json.load(response)
    return answer["ok"], answer["output"]
