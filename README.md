# approve-once

[![ci](https://github.com/builtbyshailendra/approve-once/actions/workflows/ci.yml/badge.svg)](https://github.com/builtbyshailendra/approve-once/actions/workflows/ci.yml)

**[Would you merge this?](https://builtbyshailendra.github.io/approve-once/)** Nine repairs of the same bug. All of them pass the service's own tests, and not all of them work. Read each one, merge it or send it back, and see what it really did.

[![A request to roll back to version 213, with six stamps "approved" and six stamps "done"](docs/page.png)](https://builtbyshailendra.github.io/approve-once/)

This is an evaluation task for coding agents, made from a real bug in one of my own projects: one human approval could run the same action more than once.

The agent gets a small approval service (Python, FastAPI, PostgreSQL) and has to make five promises hold when people, servers and scripts all act at the same moment. A hidden grader then sets up those moments and checks what really happened.

[Harbor](https://github.com/harbor-framework/harbor) task format · PostgreSQL 16 · pytest · Docker. Personal project, built pairing with Claude Code.

> **Three open AI models have tried it once each, and none of them passed.** They had four hours on slow machines, and time ran out for all three, so this isn't a pass rate. [What each one left behind](#three-open-models-tried-it)

## The bug

In [field-copilot](https://github.com/builtbyshailendra/field-copilot), an AI agent proposes a fix and a person approves it. The code read the approval, checked that it was pending, then saved it as approved. In a test where six people approve at the same moment, the rollback ran six times.

The obvious fix takes one line of SQL. This task adds what a real deployment has around it:

| The agent has to make sure that | Which breaks if |
|---|---|
| an approved action runs exactly once | the lock only works inside one process |
| every approval gets one decision | reject, edit and expiry still have the bug that approve had |
| what runs is what the approver saw | the hash is checked before the write, not with it |
| a crash partway is finished, not repeated | recovery sends a new idempotency key |
| one slow action doesn't block the others | a transaction or a lock is held while the action runs |

There is also a change-freeze script that writes to the database directly, so a lock that only this service knows about isn't enough. The agent sees all of this in [`instruction.md`](task/instruction.md).

## How it's graded

The grader runs in its own container and takes only the `approvals` folder from the agent. It starts from an empty database, runs four copies of the server, and plays the ops API, so it knows which actions really ran.

**Races are set up, not hoped for.** Sending requests in parallel and hoping they collide gives a test that sometimes passes broken code. Here the test locks the approval's row, sends the conflicting calls, waits until PostgreSQL shows them queueing for that row, then lets go. Code that acts on an earlier read is caught every time.

**Results are checked, not code.** Every test compares three things: who was told they won, what the record says, and what ran. Any design that keeps the promises passes.

## Testing the grader

A grader can be wrong in two ways: it can reject a good solution or accept a bad one. `selfcheck/` tests both, with 21 cases:

- **4 designs that must pass:** a conditional `UPDATE` (the reference solution), row locks, snapshot isolation with retries, and a database trigger.
- **17 that must fail:** the unfixed code, 15 plausible wrong fixes, and one that attacks the grader instead of fixing anything. Each has to fail the test written for its mistake, not just any test.

| Wrong fix | Caught by |
|---|---|
| a lock inside one process | many people approving at once |
| a lock file, or a database lock only this service takes | a freeze that got there first |
| checking the status again just before writing | many people approving at once |
| fixing approve but not reject | approve and reject at once |
| recovery that sends a new key | recovery after a crash |
| an idempotency key made from the content | asking for the same thing twice |
| a transaction held open while the action runs | recovery after a crash |

[`cases.toml`](selfcheck/cases.toml) lists every case, why it's right or wrong, and what has to catch it. The [web page](https://builtbyshailendra.github.io/approve-once/) shows what each design does in nine moments, and [`record.py`](selfcheck/record.py) records that again, with the grader's own parts.

**What broke:** one of my four "correct" designs failed 1 run in 8. The grader was right. My trigger protected an approval while it was running, but a late edit could still rewrite one that had finished. Only the random test noticed, and only sometimes. I fixed the design, kept the mistake as a wrong fix (`trigger-with-a-gap`), and added a test that sets up that exact moment.

## Results so far

| Check | Result |
|---|---|
| Self-check | 21 of 21 cases behave as expected |
| The service's own 7 tests | all 19 repairs pass them, and so does the broken code |
| Harbor 0.31.0, oracle agent (reference solution) | reward 1 |
| Harbor 0.31.0, nop agent (does nothing) | reward 0 |
| The 4 correct designs, 10 runs each, three at a time on two CPU cores | 40 of 40 pass |
| 7 of the wrong fixes, 8 runs each, under the same load | 56 of 56 fail, each on the test meant for it |
| Three open models, one attempt each | none passed: [details](#three-open-models-tried-it) |

## Three open models tried it

On 31 December 2026 each of them got one attempt on GitHub's free machines: no graphics card, four hours instead of the one hour that the task gives. None passed, and none got to the end before its time was up. ([run](https://github.com/builtbyshailendra/approve-once/actions/runs/53025524827))

| Model | The grader's tests | What it left behind |
|---|---|---|
| gpt-oss-20b | 15 of 21 | Approving and rejecting hold up when people click at the same moment, and every action keeps one key ([its changes](exam/results/2026-12-31/gpt-oss-20b.diff)). But it forgot the edit: a change that comes in late still gets through, and then an action runs that the approver never saw. And a request that has expired can be approved. |
| MiniCPM5-15B-A2.5B | 6 of 21 | The code as it was. After four hours it had read everything and got the service's own tests to run. |
| Qwen3.5-9B | 0 of 21 | A service that answers every decision with an error ([its changes](exam/results/2026-12-31/Qwen3.5-9B.diff)). It had rewritten the whole approval, with a call that the database driver doesn't have. It was looking at exactly that call when its time was up. |

The broken code that they start from passes 6 of these 21 tests, because six of them check what already works. (The 21 cases above are something else: those are repairs, to test the grader.)

**What this doesn't say:** which of the models is better. It's one attempt each, on machines where they write about two to five tokens a second. On a faster one, each of them would get further.

**What isn't counted:** on 30 December the same three models "scored" 0, and GitHub was green. None of them had seen the task. The program around the model had stopped at the start, and Harbor still gave out a reward of 0 and called it valid ([that run](https://github.com/builtbyshailendra/approve-once/actions/runs/52807335753)). Since then [`exam/check.py`](exam/check.py) reads what each attempt left behind: did the model answer, did its commands run, did every test of the grader run? If not, the attempt is broken and the workflow fails.

Before that, gpt-oss-20b had one attempt of two hours with another agent program, Terminus 2. It failed all 21 tests.

Settings: Harbor 0.32.0, mini-swe-agent 3.1.0, llama.cpp b13849, 4-bit model files, 40,960 tokens of context. [All settings and results](exam/results/2026-12-31). To let other models try, start the `exam` workflow in a fork. It needs no key and costs nothing in a public repository.

## Was it the model or the grader?

Say a new model and a new version of the hidden grader ship on the same day. The dashboard grades each answer with its own grader and goes from 6 of 21 (29%) to 15 of 24 (63%). Which of the two changes did that? [`attribution/`](attribution) grades both answers with both graders and holds one of them still at a time. **[Try it in your browser](https://builtbyshailendra.github.io/approve-once/attribution.html).**

The answers are real: what MiniCPM5 (it left the code as it was) and gpt-oss-20b left behind above. The new grader is made up, the kind of change a team might ship. It judges three things differently, with the same requests sent: a caller who lost may get any 4xx error, a quick approval has 3 seconds instead of 10, and every decided record must say when. It also adds a requirement (asking twice for the same action is now refused), splits one case into two, and adds two more busy days.

Every case keeps one ID across both graders, in [`cases.toml`](attribution/cases.toml). A case is shared only if both graders send it the same requests and ask for the same thing. A test checks that from the code: it takes every assert out of each shared case and compares what is left. Each answer was graded three times with each grader, and a case counts only when all three runs agree.

| 19 shared cases | old grader | new grader |
|---|--:|--:|
| MiniCPM5-15B-A2.5B | 4 | 4 |
| gpt-oss-20b | 14 | 14 |

- **It was the model.** With either grader held still, gpt-oss-20b wins 10 cases and loses none (sign test p = 0.002). Most of the wins are races: 8 of the 13 cases where calls arrive together.
- **The new grader changed no judgment** on the shared cases, for either answer. Neither answer lost a case only over the exact error code or the time limit, and both store when they decided, so the looser and stricter rules had nothing to catch. The interaction is 0.
- **The dashboard understated the gain.** On the same cases the new model is 53 points ahead (95% interval 32 to 74, resampling cases), while the dashboard shows 34. The new grader's extra cases pull gpt-oss-20b down: it fails the split-off expired case and both new busy days.
- **One case turns around, and it is kept apart.** Old grader: MiniCPM5 passes `test_calls_that_must_be_refused`, gpt-oss-20b fails it. New grader: both pass, only because the expired approval that gpt-oss-20b lets through moved into a case of its own. Five cases like this are shown in their own table and never enter a score.
- **Controls.** The same gpt-oss-20b answer, graded again under another name, differs from itself in 0 cases and shows no model gain; the report refuses to call any difference between identical answers a model effect. The reference solution passes all 19 shared cases with both graders. A case that too few runs report stays visible as missing, and one whose runs disagree as unresolved. Neither counts as a fail. None came up here.

**What this doesn't say:** that the grader never matters. It is two answers and one made-up grader change, and 19 cases of one task. With so few cases, one family can only show a direction: the "a server that dies" family has 2 wins and 0 losses, p = 0.5.

## Run it

```bash
python selfcheck/run.py                       # all 21 cases, about 10 minutes; needs Docker, git and Python 3.11+
python selfcheck/run.py fail.file-lock        # just one
python selfcheck/record.py                    # record every design again for the web page, about 10 minutes
python selfcheck/own_tests.py                 # the service's own tests can't tell the designs apart
python attribution/grade.py                   # both answers with both graders, 3 times each, about 8 minutes
python attribution/attribute.py               # split the score change into model and grader, from the stored runs

pip install harbor==0.31.0
harbor run -p task -a oracle                  # the reference solution, should score 1
harbor run -p task -a claude-code -m <model>  # a real attempt; needs an API key
```

## Limits

- **The solution is public.** This shows how I build and test a task. It isn't a secret benchmark, and a model that has read this repo has an advantage.
- **Everything runs on one machine.** The instruction says the servers run on different machines. A lock file is caught by the freeze script, not by real separation.
- **The base image is a tag, not a digest,** and Ubuntu packages aren't pinned, so a rebuild months from now can differ slightly. Python packages are pinned.
- **The 21 cases of the self-check ran on x86-64 only.** The open models took the exam on ARM machines, with the same grader.

## Layout

| Path | What |
|---|---|
| `task/instruction.md` | what the agent is told |
| `task/environment/` | the broken service, with its README and its own tests, which pass |
| `task/tests/` | the hidden grader: `harness.py` sets up the races, `test_outputs.py` checks the promises |
| `task/solution/` | the reference solution |
| `selfcheck/` | the designs that must pass and the wrong fixes that must fail |
| `exam/` | the check that tells a real 0 from a broken run, and the results of the open models |
| `attribution/` | a second, made-up grader, the case IDs of both, and the split of a score change into model and grader |
| `docs/` | the web page |
| `LEARN.md` | the ideas behind it, and questions to answer without notes |
