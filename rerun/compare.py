"""Compare the same repairs graded on different runners, one matched task at a time.

A raw average answers "which run scored higher". It can't tell a repair that failed from one that was
never graded, and it doesn't notice when two runs didn't grade the same things. This reads what each
trial left behind, puts every planned case into one of five outcomes from protocol.toml, and compares
two profiles only on the task IDs that both of them really scored.

    python rerun/compare.py rerun/results/trials.json            the table and the paired comparisons
    python rerun/compare.py rerun/results/trials.json --control  plus the cohort that drops a hard repair

No packages are needed.
"""
import argparse
import json
import sys
import tomllib
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROTOCOL = tomllib.loads((HERE / "protocol.toml").read_text())
CASES = (HERE.parent / PROTOCOL["workload"]["cases"]).read_text().splitlines()
SCORED = ("passed", "failed")


def outcomes(trial: dict, cases: list[str] = CASES) -> dict[str, str]:
    """Each case of one trial, as passed, failed, time_limit or infrastructure (rules 1 and 2)."""
    if trial.get("oom_killed"):
        return dict.fromkeys(cases, "infrastructure")
    report = trial.get("tests")
    if not trial.get("database_started") or report is None:
        return dict.fromkeys(cases, "time_limit" if trial.get("timed_out") else "infrastructure")
    seen: dict[str, list[str]] = {}
    for test in report:
        seen.setdefault(test.get("name", ""), []).append(test.get("status"))
    out = {}
    for case in cases:
        statuses = seen.get(case, [])
        if len(statuses) == 1 and statuses[0] in SCORED:
            out[case] = statuses[0]
        else:
            out[case] = "time_limit" if trial.get("timed_out") else "infrastructure"
    reward = trial.get("reward")
    if reward in ("0", "1") and all(v in SCORED for v in out.values()):
        if (reward == "1") != all(v == "passed" for v in out.values()):
            return dict.fromkeys(cases, "infrastructure")
    return out


def cohort(trials: list[dict], profile: str, repairs: list[str], cases: list[str] = CASES) -> dict:
    """One profile's results by task ID, and whether it covers the plan exactly once (rule 4)."""
    rows: list[tuple[str, str]] = []
    wall = []
    for trial in (t for t in trials if t["profile"] == profile):
        got = outcomes(trial, cases)
        rows += [(f"{trial['repair']} :: {case}", result) for case, result in got.items()]
        if all(v in SCORED for v in got.values()):
            wall.append(trial["seconds"])
    counts = Counter(task for task, _ in rows)
    planned = [f"{r} :: {c}" for r in repairs for c in cases]
    results = {task: result for task, result in rows}
    for task in planned:
        results.setdefault(task, "absent")
    return {
        "profile": profile,
        "results": results,
        "missing": sorted(t for t in planned if counts[t] == 0),
        "duplicated": sorted(t for t, n in counts.items() if n > 1),
        "unplanned": sorted(t for t in counts if t not in set(planned)),
        # What a plain dashboard shows: the pass rate over whatever was scored, each row as often as it appears.
        "raw_average": round(sum(r == "passed" for _, r in rows) / len(scored), 3) if (scored := [r for _, r in rows if r in SCORED]) else None,
        "seconds_per_valid_trial": round(sorted(wall)[len(wall) // 2], 1) if wall else None,
        "outcomes": dict(Counter(results[t] for t in planned)),
    }


def score_range(c: dict, repairs: list[str], cases: list[str] = CASES) -> tuple[float, float]:
    """The pass rate over the plan if every unscored case failed, and if every one passed (rule 3)."""
    planned = [f"{r} :: {k}" for r in repairs for k in cases]
    passed = sum(c["results"][t] == "passed" for t in planned)
    open_ = sum(c["results"][t] not in SCORED for t in planned)
    return round(passed / len(planned), 3), round((passed + open_) / len(planned), 3)


def paired(a: dict, b: dict, repairs: list[str], cases: list[str] = CASES) -> dict:
    """Compare two profiles on the task IDs scored in both, and say what that leaves out."""
    planned = [f"{r} :: {k}" for r in repairs for k in cases]
    both = [t for t in planned if a["results"][t] in SCORED and b["results"][t] in SCORED]
    flips = Counter(f"{a['results'][t]} -> {b['results'][t]}" for t in both if a["results"][t] != b["results"][t])
    problems = []
    for c in (a, b):
        if c["missing"] or c["duplicated"] or c["unplanned"]:
            problems.append(f"{c['profile']}: {len(c['missing'])} missing, {len(c['duplicated'])} twice, "
                            f"{len(c['unplanned'])} not in the plan")
    unscored = len(planned) - len(both)
    return {
        "a": a["profile"], "b": b["profile"],
        "matched": len(both), "planned": len(planned), "not_matched": unscored,
        "same": len(both) - sum(flips.values()), "flips": dict(flips),
        "range_a": score_range(a, repairs, cases), "range_b": score_range(b, repairs, cases),
        "raw_a": a["raw_average"], "raw_b": b["raw_average"],
        "comparable": not problems and unscored == 0,
        "why_not": problems + ([f"{unscored} of {len(planned)} task IDs are not scored in both"] if unscored else []),
    }


def control(trials: list[dict], profile: str, hard: str, easy: str) -> list[dict]:
    """The same profile, with the hardest repair dropped and the easiest one graded twice."""
    kept = [t for t in trials if not (t["profile"] == profile and t["repair"] == hard)]
    kept += [dict(t) for t in trials if t["profile"] == profile and t["repair"] == easy]
    return [dict(t, profile=f"{profile} (cherry-picked)") if t["profile"] == profile else t for t in kept]


def report(trials: list[dict], with_control: bool = False) -> dict:
    repairs = PROTOCOL["workload"]["repairs"]
    profiles = list(PROTOCOL["profiles"])
    cohorts = {p: cohort(trials, p, repairs) for p in profiles}
    pairs = [paired(cohorts[profiles[0]], cohorts[p], repairs) for p in profiles[1:]]
    out = {"cohorts": cohorts, "pairs": pairs}
    if with_control:
        base = profiles[0]
        passed = {r: sum(v == "passed" for k, v in cohorts[base]["results"].items() if k.startswith(r + " :: ")) for r in repairs}
        hard, easy = min(repairs, key=lambda r: passed[r]), max(repairs, key=lambda r: passed[r])
        picked = cohort(control(trials, base, hard, easy), f"{base} (cherry-picked)", repairs)
        out["control"] = {"dropped": hard, "doubled": easy, "cohort": picked,
                          "pair": paired(cohorts[base], picked, repairs)}
    return out


def markdown(r: dict) -> str:
    lines = ["| Profile | Passed | Real zeros | Time limit | Runner broke | Absent | Raw average | Range over the plan | Seconds per valid trial |",
             "|---|--:|--:|--:|--:|--:|--:|---|--:|"]
    repairs = PROTOCOL["workload"]["repairs"]
    for name, c in r["cohorts"].items():
        o, (lo, hi) = c["outcomes"], score_range(c, repairs)
        lines.append(f"| {name} | {o.get('passed', 0)} | {o.get('failed', 0)} | {o.get('time_limit', 0)} | "
                     f"{o.get('infrastructure', 0)} | {o.get('absent', 0)} | {c['raw_average']} | {lo} to {hi} | "
                     f"{c['seconds_per_valid_trial']} |")
    lines += ["", "| Compared | Matched task IDs | Same result | Changed | Comparable? |", "|---|--:|--:|---|---|"]
    for p in r["pairs"] + ([r["control"]["pair"]] if "control" in r else []):
        changed = ", ".join(f"{n} {k}" for k, n in p["flips"].items()) or "none"
        verdict = "yes" if p["comparable"] else "no: " + "; ".join(p["why_not"])
        lines.append(f"| {p['a']} vs {p['b']} | {p['matched']} of {p['planned']} | {p['same']} | {changed} | {verdict} |")
    return "\n".join(lines)


def main() -> int:
    args = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    args.add_argument("trials", type=Path)
    args.add_argument("--control", action="store_true", help="add the cohort that drops a hard repair and doubles an easy one")
    args.add_argument("--json", type=Path)
    args = args.parse_args()
    data = json.loads(args.trials.read_text())
    r = report(data["trials"] if isinstance(data, dict) else data, args.control)
    if args.json:
        args.json.write_text(json.dumps(r, indent=1) + "\n")
    print(markdown(r))
    return 0


if __name__ == "__main__":
    sys.exit(main())
