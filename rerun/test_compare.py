"""The comparison must keep a real zero, a non-run and a missing trial apart. No packages are needed:

    python -m unittest rerun/test_compare.py
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import compare  # noqa: E402

CASES = ["t::a", "t::b", "t::c"]


def trial(profile, repair, statuses, **kw):
    base = {"profile": profile, "repair": repair, "database_started": True, "seconds": 10.0,
            "tests": [{"name": c, "status": s} for c, s in zip(CASES, statuses)],
            "reward": "1" if all(s == "passed" for s in statuses) else "0"}
    return base | kw


class Outcomes(unittest.TestCase):
    def test_a_graded_zero_is_a_score(self):
        self.assertEqual(compare.outcomes(trial("p", "r", ["failed"] * 3), CASES), dict.fromkeys(CASES, "failed"))

    def test_memory_kill_scores_nothing_even_cases_already_reported(self):
        t = trial("p", "r", ["passed", "failed", "passed"], oom_killed=True)
        self.assertEqual(set(compare.outcomes(t, CASES).values()), {"infrastructure"})

    def test_a_time_limit_keeps_what_reported_before_it(self):
        t = trial("p", "r", ["passed"], timed_out=True)
        self.assertEqual(compare.outcomes(t, CASES), {"t::a": "passed", "t::b": "time_limit", "t::c": "time_limit"})

    def test_no_database_is_the_runner_not_the_repair(self):
        t = trial("p", "r", [], database_started=False, tests=None)
        self.assertEqual(set(compare.outcomes(t, CASES).values()), {"infrastructure"})

    def test_a_case_reported_twice_is_not_scored(self):
        t = trial("p", "r", ["passed", "passed", "passed"])
        t["tests"].append({"name": "t::a", "status": "failed"})
        self.assertEqual(compare.outcomes(t, CASES)["t::a"], "infrastructure")

    def test_a_reward_that_disagrees_with_the_report_scores_nothing(self):
        t = trial("p", "r", ["passed"] * 3, reward="0")
        self.assertEqual(set(compare.outcomes(t, CASES).values()), {"infrastructure"})


class Cohorts(unittest.TestCase):
    repairs = ["easy", "hard"]

    def trials(self):
        return [trial("roomy", "easy", ["passed"] * 3), trial("roomy", "hard", ["failed"] * 3),
                trial("tight", "easy", ["passed"] * 3), trial("tight", "hard", [], oom_killed=True, tests=None)]

    def test_a_missing_trial_is_absent_not_zero(self):
        c = compare.cohort(self.trials()[:1], "roomy", self.repairs, CASES)
        self.assertEqual(c["outcomes"], {"passed": 3, "absent": 3})
        self.assertEqual(len(c["missing"]), 3)

    def test_paired_compares_only_what_both_scored_and_gives_a_range(self):
        t = self.trials()
        a, b = (compare.cohort(t, p, self.repairs, CASES) for p in ("roomy", "tight"))
        p = compare.paired(a, b, self.repairs, CASES)
        self.assertEqual((p["matched"], p["not_matched"], p["comparable"]), (3, 3, False))
        self.assertEqual(p["range_b"], (0.5, 1.0))
        # The raw average prefers the runner that broke on the hard repair.
        self.assertGreater(b["raw_average"], a["raw_average"])

    def test_the_control_raises_the_raw_average_and_is_flagged(self):
        t = self.trials()
        picked = compare.cohort(compare.control(t, "roomy", "hard", "easy"), "roomy (cherry-picked)", self.repairs, CASES)
        base = compare.cohort(t, "roomy", self.repairs, CASES)
        self.assertEqual((base["raw_average"], picked["raw_average"]), (0.5, 1.0))
        p = compare.paired(base, picked, self.repairs, CASES)
        self.assertFalse(p["comparable"])
        self.assertEqual((len(picked["missing"]), len(picked["duplicated"])), (3, 3))


if __name__ == "__main__":
    unittest.main()
