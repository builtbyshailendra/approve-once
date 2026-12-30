"""Tests the check itself: every kind of broken run has to be noticed, and a real 0 has to count.

    python exam/test_check.py

Two attempts are recorded from real runs: one where the model worked for two hours and failed, and one where the agent
stopped with an error before the model saw the task. Harbor gave both a reward of 0 and ended without an error.
"""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import check

HERE = Path(__file__).resolve().parent
RECORDED = HERE / "recorded"
REAL, ERROR = "gpt-oss-20b", "MiniCPM5-15B-A2.5B"


class Check(unittest.TestCase):
    def setUp(self):
        self.jobs = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.jobs)

    def attempt(self, model=REAL, number=1) -> Path:
        """A copy of a recorded attempt, which a test can change."""
        shutil.copytree(RECORDED / f"{model}-1", self.jobs / f"{model}-{number}")
        return next((self.jobs / f"{model}-{number}").glob("**/task__*"))

    def change(self, file: Path, how) -> None:
        data = json.loads(file.read_text())
        how(data)
        file.write_text(json.dumps(data))

    def look(self, model=REAL, number=1) -> dict:
        return check.look(self.jobs / f"{model}-{number}", model)

    def assertBroken(self, why: str):
        a = self.look()
        self.assertEqual(a["state"], "broken")
        self.assertIn(why, a["why"])

    def grader(self, trial: Path, reward: str, status: str):
        (trial / "verifier/reward.txt").write_text(reward)
        self.change(trial / "verifier/ctrf.json", lambda d: [t.update(status=status) for t in d["results"]["tests"]])

    # ---- Real results

    def test_a_model_that_worked_and_failed(self):
        self.attempt()
        a = self.look()
        self.assertEqual((a["state"], a["tests"], len(a["failed"]), a["commands"], a["ended"]), ("failed", 21, 21, 18, "finished"))

    def test_a_model_that_passed(self):
        self.grader(self.attempt(), "1", "passed")
        a = self.look()
        self.assertEqual((a["state"], a["failed"]), ("passed", []))

    def test_a_model_that_ran_out_of_time(self):
        trial = self.attempt()
        self.change(trial / "result.json", lambda d: d.update(exception_info={"exception_type": "AgentTimeoutError"}))
        self.assertEqual((self.look()["state"], self.look()["ended"]), ("failed", "out of time"))

    # ---- Broken runs

    def test_the_recorded_error_at_the_start(self):
        self.attempt(ERROR)
        a = self.look(ERROR)
        self.assertEqual(a["state"], "broken")
        self.assertIn("Please set `model.context_window`", a["why"])

    def test_no_answer_from_the_model(self):
        trial = self.attempt()
        self.change(trial / "result.json", lambda d: d["agent_result"].update(n_output_tokens=0))
        self.assertBroken("never answered")

    def test_no_command_ran(self):
        trial = self.attempt()
        self.change(trial / "agent/trajectory.json", lambda d: [s.pop("tool_calls", None) for s in d["steps"]])
        self.assertBroken("none of its commands ran")

    def test_an_agent_that_ended_with_an_error(self):
        trial = self.attempt()
        (trial / "agent/mini-swe-agent.trajectory.json").write_text('{"info": {"exit_status": "APIConnectionError"}}')
        self.assertBroken("APIConnectionError")

    def test_a_grader_that_did_not_finish(self):
        trial = self.attempt()
        self.change(trial / "verifier/ctrf.json", lambda d: d["results"].update(tests=d["results"]["tests"][:5]))
        self.assertBroken("didn't run")

    def test_a_grader_without_a_reward(self):
        (self.attempt() / "verifier/reward.txt").write_text("")
        self.assertBroken("no reward")

    def test_a_reward_that_does_not_fit_the_tests(self):
        (self.attempt() / "verifier/reward.txt").write_text("1")
        self.assertBroken("the reward is 1, but 21 tests failed")
        self.grader(next(self.jobs.glob("**/task__*")), "0", "passed")
        self.assertBroken("the reward is 0, but 0 tests failed")

    def test_files_that_cannot_be_read(self):
        for file in ("result.json", "agent/trajectory.json", "verifier/ctrf.json"):
            with self.subTest(file):
                trial = self.attempt()
                (trial / file).write_text('{"half": ')
                self.assertBroken("can't be read")
                (trial / file).unlink()
                self.assertEqual(self.look()["state"], "missing" if file == "result.json" else "broken")
                shutil.rmtree(self.jobs / f"{REAL}-1")

    def test_the_result_of_another_model(self):
        shutil.copytree(RECORDED / f"{ERROR}-1", self.jobs / f"{REAL}-1")
        self.assertBroken("this is a result of MiniCPM5")

    def test_two_results_in_one_place(self):
        trial = self.attempt()
        shutil.copytree(trial, trial.with_name("task__again"))
        self.assertBroken("2 results")

    # ---- The command that the workflow uses

    def run_it(self, *expect) -> tuple[int, str]:
        r = subprocess.run([sys.executable, HERE / "check.py", self.jobs, "--expect", json.dumps(expect)], text=True, capture_output=True)
        return r.returncode, r.stdout + r.stderr

    def test_it_ends_with_0_only_if_everything_is_real(self):
        self.attempt()
        code, out = self.run_it([REAL, 1])
        self.assertEqual(code, 0, out)
        self.assertIn("1 of 1 attempts are real results. 0 passed.", out)
        self.assertEqual(self.run_it([REAL, 1], [REAL, 2])[0], 1, "one attempt is missing")
        self.attempt(ERROR)
        self.assertEqual(self.run_it([REAL, 1], [ERROR, 1])[0], 1, "one attempt is broken")
        self.assertEqual(self.run_it()[0], 1, "nothing was expected")


if __name__ == "__main__":
    unittest.main()
