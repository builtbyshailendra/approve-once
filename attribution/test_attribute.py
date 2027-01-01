"""Checks of the counting, with made-up runs. No Docker needed: python3 attribution/test_attribute.py"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import attribute  # noqa: E402

CASES, RULES = attribute.load_cases()


def runs(answers: dict, repeats: int = 3, drop=(), flip=()):
    """answers maps a name to (fingerprint, a function from case ID and grader to passed). drop and flip name
    (answer, grader, case ID, repeat) cells to leave out or turn around."""
    made = []
    for repeat in range(1, repeats + 1):
        for answer, (sha, passes) in answers.items():
            for grader, key in (("old", "v1"), ("new", "v2")):
                tests = {}
                for case_id, case in CASES.items():
                    if not case.get(key) or (answer, grader, case_id, repeat) in drop or (answer, grader, case_id, "*") in drop:
                        continue
                    passed = passes(case_id, grader) != ((answer, grader, case_id, repeat) in flip)
                    tests[case[key]] = "passed" if passed else "failed"
                made.append({"answer": answer, "answer_sha256": sha, "grader": grader, "repeat": repeat, "tests": tests})
    return made


def score(result, key):
    return result["scores"][key]


class Study(unittest.TestCase):
    def test_the_case_list_matches_the_old_grader(self):
        self.assertEqual(sum(1 for c in CASES.values() if c.get("v1")), 21)

    def test_shared_cases_send_the_same_requests_under_both_graders(self):
        self.assertEqual(attribute.check_graders(CASES), [])

    def test_a_changed_request_is_caught_and_a_changed_assert_is_not(self):
        base = "def test_x(server):\n    a = server.create()\n    assert a == 1\n"
        self.assertEqual(attribute.requests_sent(base, "test_x"),
                         attribute.requests_sent(base.replace("a == 1", "a in (1, 2)"), "test_x"))
        self.assertNotEqual(attribute.requests_sent(base, "test_x"),
                            attribute.requests_sent(base.replace("server.create()", "server.create(ttl_seconds=0)"), "test_x"))

    def test_identical_answers_cannot_create_a_model_gain(self):
        same = lambda case, grader: case in ("C04", "C05")
        made = runs({"a": ("f00d", same), "b": ("f00d", same)}, flip={("b", "new", "C06", r) for r in (1, 2, 3)})
        result = attribute.attribute(CASES, RULES, made, "a", "b")
        self.assertTrue(result["identical_answers"])
        self.assertEqual(result["model_effect"]["new grader"]["cases"], 0)
        self.assertEqual(result["model_effect"]["old grader"]["cases"], 0)
        self.assertEqual(result["noise"], ["C06"])
        self.assertEqual([r["wins"] for r in result["paired"]], [0, 0])

    def test_a_missing_output_stays_visible_and_is_not_a_fail(self):
        made = runs({"a": ("a1", lambda c, g: False), "b": ("b1", lambda c, g: True)}, drop={("b", "new", "C09", "*")})
        result = attribute.attribute(CASES, RULES, made, "a", "b")
        self.assertEqual(result["common"], result["shared"] - 1)
        self.assertNotIn("C09", [r["id"] for r in result["per_case"]])
        self.assertIn(("C09", "b", "new", "missing"), [(r["id"], r["answer"], r["grader"], r["outcome"]) for r in result["left_out"]])
        missing = {(c["answer"], c["grader"]): c["missing"] for c in result["coverage"]}
        self.assertEqual(missing[("b", "new")], 1)
        self.assertEqual(score(result, "newer_new"), result["common"])  # every counted case passed; none became a fail

    def test_runs_that_disagree_leave_a_case_unresolved(self):
        made = runs({"a": ("a1", lambda c, g: True), "b": ("b1", lambda c, g: True)}, flip={("a", "old", "C15", 2)})
        result = attribute.attribute(CASES, RULES, made, "a", "b")
        self.assertIn(("C15", "unresolved"), [(r["id"], r["outcome"]) for r in result["left_out"]])
        self.assertNotIn("C15", [r["id"] for r in result["per_case"]])

    def test_one_report_is_not_enough(self):
        made = runs({"a": ("a1", lambda c, g: True), "b": ("b1", lambda c, g: True)},
                    drop={("a", "old", "C04", 1), ("a", "old", "C04", 2)})
        result = attribute.attribute(CASES, RULES, made, "a", "b")
        self.assertIn(("C04", "missing"), [(r["id"], r["outcome"]) for r in result["left_out"]])

    def test_changed_requirements_and_requests_go_to_their_own_panel(self):
        made = runs({"a": ("a1", lambda c, g: True), "b": ("b1", lambda c, g: True)})
        result = attribute.attribute(CASES, RULES, made, "a", "b")
        apart = {r["id"] for r in result["panel"]}
        self.assertEqual(apart, {"C02", "C03", "C22", "C23", "C24"})
        self.assertFalse(apart & {r["id"] for r in result["per_case"]})

    def test_the_parts_add_up(self):
        older = lambda case, grader: case in ("C04", "C05", "C11") or (grader == "new" and case == "C12")
        newer = lambda case, grader: case in ("C04", "C06", "C07", "C11") or (grader == "new" and case in ("C12", "C13"))
        result = attribute.attribute(CASES, RULES, runs({"a": ("a1", older), "b": ("b1", newer)}), "a", "b")
        s, m, g = result["scores"], result["model_effect"], result["grader_effect"]
        self.assertEqual(s["newer_new"] - s["older_old"], m["old grader"]["cases"] + g["b"]["cases"])
        self.assertEqual(s["newer_new"] - s["older_old"], g["a"]["cases"] + m["new grader"]["cases"])
        self.assertEqual(result["interaction"]["cases"], m["new grader"]["cases"] - m["old grader"]["cases"])
        self.assertEqual(result["interaction"]["cases"], 1)  # C13
        self.assertEqual([r["id"] for r in result["reversals"]], ["C13"])

    def test_the_sign_test(self):
        self.assertAlmostEqual(attribute.sign_test(5, 0), 0.0625)
        self.assertAlmostEqual(attribute.sign_test(3, 3), 1.0)
        self.assertAlmostEqual(attribute.sign_test(0, 0), 1.0)


if __name__ == "__main__":
    unittest.main()
