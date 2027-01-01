"""Was it the model or the grading change? Splits a score change into the two, from runs.json.

    python attribution/attribute.py                          MiniCPM5 against gpt-oss-20b, writes the report
    python attribution/attribute.py --older A --newer B      any two answers that grade.py graded

A new model and a new grader shipped on the same day, and the score went up. This grades both answers with both
graders on the cases the graders share, and reports the four scores, the difference between the answers with the
grader held fixed, the difference between the graders with the answer held fixed, and how much the two depend on each
other. The counting is in report.sql. Only the standard library is needed.
"""
import argparse
import ast
import json
import math
import random
import re
import sqlite3
import sys
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
GRADERS = {"old": ROOT / "task/tests/test_outputs.py", "new": HERE / "rubric-v2/test_outputs.py"}
RUNS = HERE / "results/runs.json"


class Invalid(Exception):
    """The study can't be read as it is."""


def load_cases(path: Path = HERE / "cases.toml") -> tuple[dict, dict]:
    data = tomllib.loads(path.read_text())
    rules = data.pop("rules")
    for case_id, case in data.items():
        if not re.fullmatch(r"C\d\d", case_id) or not (case.get("v1") or case.get("v2")) or "family" not in case:
            raise Invalid(f"{case_id} needs an ID like C01, a family and at least one grader's node")
        case.setdefault("input", "same")
        case.setdefault("requirement", "same")
        case.setdefault("rule", "")
        for code in case["rule"].split():
            if code not in rules:
                raise Invalid(f"{case_id} names the rule {code}, which cases.toml doesn't describe")
    nodes = [case["v1"] for case in data.values() if case.get("v1")]
    listed = (ROOT / "exam/grader_cases.txt").read_text().split()
    if sorted(f"test_outputs.py::{node}" for node in nodes) != sorted(listed):
        raise Invalid("cases.toml and exam/grader_cases.txt don't list the same cases of the old grader")
    return data, rules


def _functions(source: str) -> dict[str, ast.FunctionDef]:
    return {node.name: node for node in ast.parse(source).body if isinstance(node, ast.FunctionDef)}


class _NoAsserts(ast.NodeTransformer):
    """What a test sends: its code with every assert taken out. An assert can read the record, but it doesn't change
    what the answer is asked to do."""

    def visit_Assert(self, node):
        return None

    def visit_FunctionDef(self, node):
        self.generic_visit(node)
        if node.body and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant):
            node.body = node.body[1:]  # a docstring isn't a request
        return node


def requests_sent(source: str, name: str) -> str:
    function = _functions(source)[name]
    return ast.dump(_NoAsserts().visit(ast.parse(ast.unparse(function))), include_attributes=False)


def rules_in(source: str, name: str) -> set[str]:
    """The rule codes that a test of the new grader carries, in its own lines or in check_one_decision."""
    functions = _functions(source)
    lines = source.splitlines()

    def codes(function):
        text = "\n".join(lines[function.lineno - 1:function.end_lineno])
        return {code for comment in re.findall(r"#[^\n]*", text) for code in re.findall(r"\bJ\d\b", comment)}

    found = codes(functions[name])
    if any(isinstance(n, ast.Call) and getattr(n.func, "id", None) == "check_one_decision"
           for n in ast.walk(functions[name])):
        found |= codes(functions["check_one_decision"])
    return found


def check_graders(cases: dict) -> list[str]:
    """Every shared case must send the same requests under both graders and carry the rules that cases.toml says."""
    old, new = (path.read_text() for path in GRADERS.values())
    problems = []
    for case_id, case in cases.items():
        if not (case.get("v1") and case.get("v2")):
            continue
        name_old, name_new = case["v1"].split("[")[0], case["v2"].split("[")[0]
        same = name_old == name_new and requests_sent(old, name_old) == requests_sent(new, name_new)
        if case["input"] == "same" and not same:
            problems.append(f"{case_id} sends other requests with the new grader, but cases.toml says the input is the same")
        if case["input"] == "same" and case["requirement"] == "same" and rules_in(new, name_new) != set(case["rule"].split()):
            problems.append(f"{case_id}: cases.toml says rule '{case['rule']}', the new grader's code carries "
                            f"{' '.join(sorted(rules_in(new, name_new))) or 'none'}")
    return problems


def database(cases: dict, runs: list[dict], older: str, newer: str) -> sqlite3.Connection:
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE cases (id TEXT PRIMARY KEY, family TEXT, v1 TEXT, v2 TEXT, input TEXT, requirement TEXT, rule TEXT)")
    db.execute("CREATE TABLE runs (run INTEGER PRIMARY KEY, answer TEXT, sha TEXT, grader TEXT, repeat INTEGER, reported INTEGER)")
    db.execute("CREATE TABLE results (run INTEGER, node TEXT, status TEXT)")
    db.execute("CREATE TABLE pair (role TEXT, answer TEXT)")
    db.executemany("INSERT INTO cases VALUES (?, ?, ?, ?, ?, ?, ?)",
                   [(k, c["family"], c.get("v1"), c.get("v2"), c["input"], c["requirement"], c["rule"]) for k, c in cases.items()])
    for number, run in enumerate(runs):
        db.execute("INSERT INTO runs VALUES (?, ?, ?, ?, ?, ?)", (number, run["answer"], run["answer_sha256"], run["grader"],
                                                                  run["repeat"], run["tests"] is not None))
        db.executemany("INSERT INTO results VALUES (?, ?, ?)", [(number, node, status) for node, status in (run["tests"] or {}).items()])
    db.executemany("INSERT INTO pair VALUES (?, ?)", [("older", older), ("newer", newer)])
    return db


def queries() -> dict[str, str]:
    parts = re.split(r"^-- name: (\w+)\n", (HERE / "report.sql").read_text(), flags=re.MULTILINE)
    return dict(zip(parts[1::2], parts[2::2]))


def rows(db: sqlite3.Connection, sql: str) -> list[dict]:
    cursor = db.execute(sql)
    return [dict(zip([d[0] for d in cursor.description], row)) for row in cursor]


def sign_test(wins: int, losses: int) -> float:
    """Two-sided exact p-value for wins against losses, ties left out."""
    n = wins + losses
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, k) for k in range(min(wins, losses) + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def interval(values: list[int], draws: int = 10_000, seed: int = 2027) -> tuple[float, float]:
    """95% bootstrap interval of the mean of per-case differences, resampling cases."""
    if not values:
        return (0.0, 0.0)
    pick = random.Random(seed)
    means = sorted(sum(pick.choices(values, k=len(values))) / len(values) for _ in range(draws))
    return (means[int(0.025 * draws)], means[int(0.975 * draws) - 1])


def attribute(cases: dict, rules: dict, runs: list[dict], older: str, newer: str) -> dict:
    answers = {run["answer"] for run in runs}
    for name in (older, newer):
        if name not in answers:
            raise Invalid(f"runs.json has no answer called {name!r}")
    shas = {run["answer"]: run["answer_sha256"] for run in runs}
    for run in runs:
        if run["answer_sha256"] != shas[run["answer"]]:
            raise Invalid(f"{run['answer']} was not the same answer in every run")
    identical = shas[older] == shas[newer]

    db = database(cases, runs, older, newer)
    sql = queries()
    db.executescript(sql["views"])
    per_case = rows(db, sql["per_case"])
    n = len(per_case)

    def score(key):
        return sum(row[key] for row in per_case)

    four = {key: score(key) for key in ("older_old", "older_new", "newer_old", "newer_new")}
    # Per case, each effect is a difference of two passes (-1, 0 or 1). Two identical answers can't differ by model,
    # whatever the grader did between runs: a difference there is noise, and it is reported as such.
    model_old = [0 if identical else r["newer_old"] - r["older_old"] for r in per_case]
    model_new = [0 if identical else r["newer_new"] - r["older_new"] for r in per_case]
    grader_older = [r["older_new"] - r["older_old"] for r in per_case]
    grader_newer = [r["newer_new"] - r["newer_old"] for r in per_case]
    both = [b - a for a, b in zip(model_old, model_new)]

    def effect(values):
        low, high = interval(values)
        return {"cases": sum(values), "points": round(100 * sum(values) / n, 1) if n else 0.0,
                "interval_points": [round(100 * low, 1), round(100 * high, 1)]}

    paired = rows(db, sql["paired"])
    families = rows(db, sql["families"])
    for family in families:
        family["p_old"] = round(sign_test(family["wins_old"], family["losses_old"]), 3)
        family["p_new"] = round(sign_test(family["wins_new"], family["losses_new"]), 3)
    for row in paired:
        row["p"] = round(sign_test(row["wins"], row["losses"]), 4)
    noise = []
    if identical:
        noise = [r["id"] for r in per_case if r["newer_old"] != r["older_old"] or r["newer_new"] != r["older_new"]]
        paired = [{**row, "wins": 0, "losses": 0} for row in paired]

    result = {
        "older": older, "newer": newer, "identical_answers": identical, "answers": {older: shas[older], newer: shas[newer]},
        "repeats": max(run["repeat"] for run in runs),
        "shared": sum(1 for c in cases.values() if c.get("v1") and c.get("v2") and c["input"] == "same" and c["requirement"] == "same"),
        "common": n,
        "scores": four,
        "model_effect": {"old grader": effect(model_old), "new grader": effect(model_new)},
        "grader_effect": {older: effect(grader_older), newer: effect(grader_newer)},
        "interaction": effect(both),
        "headline": rows(db, sql["headline"]),
        "coverage": rows(db, sql["coverage"]),
        "left_out": rows(db, sql["left_out"]),
        "paired": paired,
        "families": families,
        "changed_judgments": rows(db, sql["changed_judgments"]),
        "reversals": rows(db, sql["reversals"]),
        "panel": rows(db, sql["panel"]),
        "noise": noise,
        "per_case": per_case,
        "rules": rules,
        "cases": {k: {key: c.get(key) for key in ("family", "v1", "v2", "input", "requirement", "rule")} for k, c in cases.items()},
    }
    db.close()
    return result


def text(result: dict, control: dict | None = None) -> str:
    older, newer, s, n = result["older"], result["newer"], result["scores"], result["common"]
    pct = lambda k: f"{s[k]} of {n}"
    head = {row["answer"]: row for row in result["headline"]}
    effect = lambda e: f"{e['cases']:+d} cases ({e['points']:+.1f} points, 95% interval {e['interval_points'][0]:+.1f} to {e['interval_points'][1]:+.1f})"
    out = [
        f"# {older} against {newer}",
        "",
        "What a dashboard shows, each answer with its own grader:",
        f"  {older} with the old grader: {head[older]['pass']} of {head[older]['cases']}",
        f"  {newer} with the new grader: {head[newer]['pass']} of {head[newer]['cases']}",
        "",
        (f"The same answers, both graders, on the {n} shared cases that every run settled "
         f"({result['shared']} shared, {result['repeats']} runs each):"),
        "",
        f"  {'':28} {'old grader':>12} {'new grader':>12}",
        f"  {older:28} {pct('older_old'):>12} {pct('older_new'):>12}",
        f"  {newer:28} {pct('newer_old'):>12} {pct('newer_new'):>12}",
        "",
        f"Model, old grader held fixed:  {effect(result['model_effect']['old grader'])}",
        f"Model, new grader held fixed:  {effect(result['model_effect']['new grader'])}",
        f"Grader, {older} held fixed: {effect(result['grader_effect'][older])}",
        f"Grader, {newer} held fixed: {effect(result['grader_effect'][newer])}",
        f"Interaction: {effect(result['interaction'])}",
    ]
    if result["identical_answers"]:
        out += ["", (f"The two answers are identical ({result['answers'][older]}). Any difference between them is the grader's "
                     f"noise, not a model: {', '.join(result['noise']) or 'none'}.")]
    out += ["", "Paired, with each grader (wins: only the newer answer passes; losses: only the older one):"]
    out += [f"  {r['grader']} grader: {r['wins']} wins, {r['losses']} losses, {r['both_pass']} both pass, "
            f"{r['both_fail']} both fail, sign test p = {r['p']}" for r in result["paired"]]
    out += ["", "By family (wins/losses with the old grader, then the new one; sign test p):"]
    out += [f"  {f['family']:28} {f['cases']:2} cases  {f['wins_old']}/{f['losses_old']} p={f['p_old']}  "
            f"{f['wins_new']}/{f['losses_new']} p={f['p_new']}" for f in result["families"]]
    out += ["", "Shared cases that didn't count, by answer and grader:"]
    out += [f"  {c['answer']:28} {c['grader']} grader: {c['unresolved']} unresolved, {c['missing']} missing" for c in result["coverage"]]
    out += [f"    {r['id']} {r['answer']}, {r['grader']} grader: {r['outcome']} ({r['passed']} of {r['reported']} runs passed)"
            for r in result["left_out"]]
    out += ["", "Judged differently by the two graders, same answer:"]
    out += [f"  {r['id']} {r['answer']}: {'pass' if r['old'] else 'fail'} -> {'pass' if r['new'] else 'fail'}  ({r['rule']})"
            for r in result["changed_judgments"]] or ["  none"]
    out += ["", "Reversals (the grader changes who is ahead):"]
    out += [f"  {r['id']} {r['family']}: old grader {r['older_old']}-{r['newer_old']}, new grader {r['older_new']}-{r['newer_new']}  ({r['rule']})"
            for r in result["reversals"]] or ["  none"]
    out += ["", "Not comparable, shown apart (changed requests, changed requirement, or only in one grader):"]
    seen = {}
    for r in result["panel"]:
        seen.setdefault(r["id"], []).append(f"{r['answer']} {r['grader']}: {r['outcome']}")
    for case_id, cells in seen.items():
        case = result["cases"][case_id]
        why = case["requirement"] if case["requirement"] != "same" else case["input"] if case["input"] != "same" else "only in one grader"
        out.append(f"  {case_id} {why}")
        out.append(f"      {'; '.join(cells)}")
    if control:
        out += ["", (f"Control: {control['older']} graded twice. Cases where the two gradings disagreed: "
                     f"{', '.join(control['noise']) or 'none'}. Model effect: {control['model_effect']['old grader']['cases']} "
                     f"and {control['model_effect']['new grader']['cases']}.")]
    return "\n".join(out) + "\n"


def recorded(runs: list[dict]) -> str:
    """Do the stored answers fail, with the old grader, what they failed in the exam itself?"""
    exam = {row["model"]: sorted(row["failed"]) for row in json.loads((ROOT / "exam/results/2026-12-31/results.json").read_text())}
    lines = []
    for name, failed in exam.items():
        graded = [sorted(n for n, status in run["tests"].items() if status != "passed")
                  for run in runs if run["answer"] == name and run["grader"] == "old" and run["tests"] is not None]
        if graded:
            same = all(g == failed for g in graded)
            lines.append(f"Control: {name} fails {'the same' if same else 'other'} {len(failed)} cases with the old grader "
                         f"as in the exam, in {sum(g == failed for g in graded)} of {len(graded)} runs.\n")
    return "".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--older", default="MiniCPM5-15B-A2.5B")
    parser.add_argument("--newer", default="gpt-oss-20b")
    parser.add_argument("--runs", type=Path, default=RUNS)
    parser.add_argument("--write", action="store_true", help="write results/report.{txt,json} and docs/attribution-data.js")
    args = parser.parse_args()
    try:
        cases, rules = load_cases()
        problems = check_graders(cases)
        if problems:
            raise Invalid("\n".join(problems))
        runs = json.loads(args.runs.read_text())["runs"]
        result = attribute(cases, rules, runs, args.older, args.newer)
        control = attribute(cases, rules, runs, "gpt-oss-20b", "gpt-oss-20b, graded again") \
            if {"gpt-oss-20b", "gpt-oss-20b, graded again"} <= {r["answer"] for r in runs} else None
        sanity = attribute(cases, rules, runs, args.older, "reference solution") \
            if "reference solution" in {r["answer"] for r in runs} else None
    except Invalid as problem:
        sys.exit(f"attribute: {problem}")
    report = text(result, control)
    if sanity:
        s = sanity["scores"]
        report += (f"Control: the reference solution passes {s['newer_old']} of {sanity['common']} shared cases with the old grader "
                   f"and {s['newer_new']} with the new one.\n")
    report += recorded(runs)
    print(report, end="")
    if args.write:
        (HERE / "results/report.txt").write_text(report)
        bundle = {"result": result, "control": control, "sanity": sanity and {"scores": sanity["scores"], "common": sanity["common"]}}
        (HERE / "results/report.json").write_text(json.dumps(bundle, indent=1) + "\n")
        (ROOT / "docs/attribution-data.js").write_text("window.ATTRIBUTION = " + json.dumps(bundle) + ";\n")


if __name__ == "__main__":
    main()
