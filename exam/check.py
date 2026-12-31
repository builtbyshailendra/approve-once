"""Tells real results of the exam from broken runs.

A reward of 0 can mean two different things: the model tried and failed, or it never got to work. Harbor writes both into
the same place and ends without an error either way, so a green workflow doesn't prove anything. This reads what each
attempt left behind and puts it into one of four groups:

    passed    the grader accepted the repair
    failed    the model worked on it, and the grader rejected the repair
    broken    something around the model went wrong, so this says nothing about the model
    missing   the attempt left no result behind

    python exam/check.py JOBS --expect '[["gpt-oss-20b", 1], ["gpt-oss-20b", 2]]' [--json FILE]

JOBS has one folder for each attempt, named MODEL-NUMBER, with Harbor's job in it. Each model and attempt pair must
be unique. The checker exits with 1 for broken or missing attempts and 2 for invalid arguments. No packages are needed.
"""
import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

# Full pytest node IDs, including both sides of each race. selfcheck/run.py checks this list against the reference run.
GRADER_CASES = Path(__file__).with_name("grader_cases.txt")
# How mini-swe-agent may end. Anything else is an error in the program around the model.
ENDS = {"Submitted", "LimitsExceeded", "TimeExceeded", "RepeatedFormatError"}


class Broken(Exception):
    """Why this attempt says nothing about the model."""


def read(path: Path):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        raise Broken(f"{path.name} is missing") from None
    except ValueError:
        raise Broken(f"{path.name} can't be read") from None


def last_words(folder: Path) -> str:
    """The last line that says something in what the agent printed."""
    for name in ("agent/mini-swe-agent.txt", "exception.txt"):
        if (folder / name).exists():
            for line in reversed((folder / name).read_text(errors="replace").splitlines()):
                line = line.strip(" │╰╯─╭╮\t")
                if line and line != "stderr: None":
                    return line[:160]
    return ""


def what_the_model_did(folder: Path) -> dict:
    """Counts in the log of the conversation. Harbor writes it in the same form for every agent."""
    steps = [s for s in read(folder / "agent/trajectory.json").get("steps", []) if s.get("source") == "agent"]
    return {
        "answers": sum((s.get("metrics") or {}).get("completion_tokens", 0) > 0 for s in steps),
        "commands": sum(len(s.get("tool_calls") or []) for s in steps if (s.get("observation") or {}).get("results")),
    }


def what_the_grader_said(folder: Path) -> tuple[float, int, list[str]]:
    """The reward, how many tests ran, and which of them failed."""
    written = folder / "verifier/reward.txt"
    text = written.read_text().strip() if written.exists() else ""
    if text not in ("0", "1", "0.0", "1.0"):
        raise Broken(f"the grader's reward is {text!r}" if text else "the grader gave no reward")
    report = read(folder / "verifier/ctrf.json")
    results = report.get("results") if isinstance(report, dict) else None
    tests = results.get("tests") if isinstance(results, dict) else None
    if not isinstance(tests, list):
        raise Broken("the grader didn't report a list of tests")
    cases = GRADER_CASES.read_text().splitlines()
    expected = set(cases)
    if not cases or "" in expected or len(cases) != len(expected):
        raise Broken("invalid grader case list")
    seen, failed = set(), []
    for case in tests:
        if not isinstance(case, dict) or not isinstance(case.get("name"), str):
            raise Broken("the grader reported a test without a name")
        name, status = case["name"], case.get("status")
        if name not in expected:
            raise Broken(f"the grader reported an unexpected test: {name}")
        if name in seen:
            raise Broken(f"the grader repeated {name}")
        seen.add(name)
        if status == "failed":
            failed.append(name.split("::")[-1])
        elif status != "passed":
            raise Broken(f"the grader reported {status!r} for {name}")
    if missing := expected - seen:
        raise Broken(f"the grader didn't run {len(missing)} tests, including {min(missing)}")
    if (float(text) == 1) != (not failed):
        raise Broken(f"the reward is {text}, but {len(failed)} tests failed")
    return float(text), len(tests), failed


def look(folder: Path, model: str) -> dict:
    """What came out of one attempt."""
    found = sorted(folder.glob("**/task__*/result.json")) if folder.is_dir() else []
    if not found:
        return {"state": "missing", "why": "no result was left behind" if folder.is_dir() else "nothing was left behind"}
    trial, out = found[0].parent, {}
    try:
        if len(found) > 1:
            raise Broken(f"{len(found)} results, where one was expected")
        result = read(found[0])
        agent, tokens = result.get("agent_info") or {}, result.get("agent_result") or {}
        out |= {"agent": f"{agent.get('name')} {agent.get('version')}", "task": (result.get("task_checksum") or "")[:12],
                "tokens_in": tokens.get("n_input_tokens") or 0, "tokens_out": tokens.get("n_output_tokens") or 0}
        ran = result.get("agent_execution") or {}
        if ran.get("started_at") and ran.get("finished_at"):
            out["minutes"] = round(minutes(ran["started_at"], ran["finished_at"]))
        if (name := (agent.get("model_info") or {}).get("name")) != model:
            raise Broken(f"this is a result of {name}")
        # First the agent, because a grader that looks at untouched code gives a reward of 0 as well.
        error = (result.get("exception_info") or {}).get("exception_type")
        if error and error != "AgentTimeoutError":
            raise Broken(f"{error}: {last_words(trial)}")
        out |= what_the_model_did(trial)
        if not out["answers"] or not out["tokens_out"]:
            raise Broken("the model never answered")
        if not out["commands"]:
            raise Broken("the model answered, but none of its commands ran")
        out["ended"] = "out of time" if error else "finished"
        own = trial / "agent/mini-swe-agent.trajectory.json"
        if own.exists() and not error:
            out["ended"] = read(own).get("info", {}).get("exit_status") or "without saying why"
            if out["ended"] not in ENDS:
                raise Broken(f"the agent ended with {out['ended']}")
        # Even a consistent test report is unusable if Harbor invalidated the reward.
        if result.get("reward_valid") is not True:
            raise Broken("Harbor did not confirm reward_valid")
        reward, tests, failed = what_the_grader_said(trial)
        return out | {"state": "passed" if reward else "failed", "tests": tests, "failed": failed}
    except Broken as e:
        return out | {"state": "broken", "why": str(e)}


def minutes(began: str, ended: str) -> float:
    began, ended = (datetime.fromisoformat(t.replace("Z", "+00:00")) for t in (began, ended))
    return (ended - began).total_seconds() / 60


def table(attempts: list[dict]) -> str:
    lines = ["| Model | Attempt | Result | Tests passed | Commands | Tokens written | Minutes | |", "|---|--:|---|--:|--:|--:|--:|---|"]
    for a in attempts:
        passed = f"{a['tests'] - len(a['failed'])} of {a['tests']}" if "tests" in a else ""
        lines.append(f"| {a['model']} | {a['attempt']} | {a['state']} | {passed} | {a.get('commands', '')} | {a.get('tokens_out', '')} | {a.get('minutes', '')} | {a.get('why') or a.get('ended', '')} |".replace("\n", " "))
    return "\n".join(lines)


def expected_attempts(text: str) -> list[tuple[str, int]]:
    pairs = json.loads(text)
    if not isinstance(pairs, list):
        raise argparse.ArgumentTypeError("expected a list of model and attempt pairs")
    seen = set()
    attempts = []
    for pair in pairs:
        if (not isinstance(pair, list) or len(pair) != 2 or not isinstance(pair[0], str)
                or not pair[0].strip() or type(pair[1]) is not int):
            raise argparse.ArgumentTypeError("each pair needs a model name and an integer attempt number")
        model, number = pair
        if (model, number) in seen:
            raise argparse.ArgumentTypeError(f"duplicate attempt {number} for {model}")
        seen.add((model, number))
        attempts.append((model, number))
    return attempts


def main() -> int:
    args = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    args.add_argument("jobs", type=Path)
    args.add_argument("--expect", required=True, type=expected_attempts, help='[["MODEL", NUMBER], ...]')
    args.add_argument("--json", type=Path, help="write the results here too")
    args = args.parse_args()
    attempts = [{"model": m, "attempt": n} | look(args.jobs / f"{m}-{n}", m) for m, n in args.expect]
    if args.json:
        args.json.write_text(json.dumps(attempts, indent=1) + "\n")
    real = [a for a in attempts if a["state"] in ("passed", "failed")]
    print(table(attempts))
    print(f"\n{len(real)} of {len(attempts)} attempts are real results. {sum(a['state'] == 'passed' for a in real)} passed.")
    return int(not attempts or len(real) < len(attempts))


if __name__ == "__main__":
    sys.exit(main())
