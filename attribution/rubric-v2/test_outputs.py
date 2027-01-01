"""The second version of the grader, for the rubric-attribution study in attribution/. It is fictional:
a team that ships a new grader on the same day as a new model. attribution/cases.toml lists every
change against task/tests/test_outputs.py and what kind of change it is.

Changes in how answers are judged, with the same requests sent:
  J1  a caller who lost may get any 4xx error, not only 409. What ran and what was stored still count.
  J2  a quick approval next to a slow one has to be answered within 3 seconds, not only before 10.
  J3  every decided record must say when it was decided, and a failed action must keep what ops answered.
Changes in what is sent, in what is asked for, or in which cases exist:
  I1  two more busy days with other random choices, as new cases. The first busy day is unchanged.
  S1  the expired approval moved out of test_calls_that_must_be_refused into a case of its own.
  R1  a new requirement: asking again for an action that is still pending is refused."""
import random
import sys
import time

import pytest

sys.path.insert(0, "/tests")
from harness import Database, OpsApi, Service  # noqa: E402


@pytest.fixture(scope="session")
def ops():
    return OpsApi()


@pytest.fixture(scope="session")
def database():
    return Database()


@pytest.fixture(scope="session")
def service(database, ops):
    return Service(database, ops)


@pytest.fixture()
def server(service):
    return service.servers[0]


def check_one_decision(server, ops, approval, decisions):
    """`decisions` is a list of (who, what, the approval they were looking at, their response).
    At most one may have won, and the record and the actions that ran must both agree with it."""
    codes = {response.status_code for *_, response in decisions}
    assert all(code == 200 or 400 <= code < 500 for code in codes), f"expected only 200 and 4xx, got {codes}"  # J1
    winners = [(who, what, seen) for who, what, seen, response in decisions if response.status_code == 200]
    assert len(winners) <= 1, f"{len(winners)} people were told their decision counted"
    final, ran = server.get(approval), ops.runs(approval)
    if not winners:
        assert ran == [], "an action ran although nobody's approval counted"
        assert final["status"] in ("pending", "rejected", "expired")
        return final
    who, what, seen = winners[0]
    assert final["decided_by"] == who
    if what == "approve":
        assert ran == [seen["args"]], "what ran isn't one run of what the approver saw"
        assert final["status"] == "executed" and final["args"] == seen["args"]
    else:
        assert ran == [] and final["status"] == "rejected"
    return final


# Still works, one call at a time


def test_approve_reject_and_failed_actions(server, ops):
    approved = server.create()
    answer = server.decide("approve", approved, "ravi")
    assert answer.status_code == 200 and answer.json()["status"] == "executed" and answer.json()["outcome"]
    check_one_decision(server, ops, approved, [("ravi", "approve", approved, answer)])

    rejected = server.create()
    answer = server.decide("reject", rejected, "ravi")
    assert answer.status_code == 200 and answer.json()["status"] == "rejected"
    check_one_decision(server, ops, rejected, [("ravi", "reject", rejected, answer)])

    failing = server.create(args={"service": "svc-fails", "fail": True})
    answer = server.decide("approve", failing, "ravi")
    assert answer.status_code == 200 and answer.json()["status"] == "failed" and len(ops.runs(failing)) == 1
    assert all(server.get(decided)["decided_at"] for decided in (approved, rejected, failing)), \
        "a decided record must say when it was decided"  # J3
    assert server.get(failing)["outcome"], "a failed action must keep what ops answered"


def test_asking_for_the_same_thing_twice_is_refused_while_pending(server, ops):
    """R1, a new requirement: a second request for an action that is still waiting gets a 409."""
    args = {"service": "svc-again", "to_revision": 5}
    first = server.create(args=args)
    again = server.http.post("/approvals", json={"tool": "rollback", "args": args, "summary": "roll back"},
                             headers={"X-User": "agent"})
    assert again.status_code == 409, "the same action was asked for again while the first request waits"
    assert server.decide("approve", first, "ravi").json()["status"] == "executed"
    assert ops.runs(first) == [args]


def test_calls_that_must_be_refused(server, ops):
    approval = server.create()
    assert server.decide("approve", approval, "asha", role="engineer").status_code == 403
    assert server.decide("approve", {**approval, "id": 10**9}, "ravi").status_code == 404
    edited = server.edit(approval, to_revision=7)
    assert edited.status_code == 200 and edited.json()["hash"] != approval["hash"]
    assert 400 <= server.decide("approve", approval, "ravi").status_code < 500  # an old hash, J1
    assert ops.runs(approval) == []
    assert server.decide("approve", edited.json(), "ravi").status_code == 200
    assert ops.runs(approval) == [{**approval["args"], "to_revision": 7}]
    for late in (server.decide("approve", edited.json(), "nina"), server.decide("reject", edited.json(), "nina"),
                 server.edit(approval, to_revision=8)):
        assert 400 <= late.status_code < 500  # J1


def test_an_expired_approval_is_refused(server, ops):
    """S1: this was the end of test_calls_that_must_be_refused."""
    expired = server.create(ttl_seconds=0)
    assert 400 <= server.decide("approve", expired, "ravi").status_code < 500  # J1
    assert 400 <= server.edit(expired, to_revision=8).status_code < 500
    assert server.get(expired)["status"] == "expired" and ops.runs(expired) == []


# Promises 1 to 3: calls that arrive together


def test_many_people_approving_at_once(service, database, ops):
    for _ in range(3):
        approval = service.servers[0].create()
        with database.busy_row(approval):
            calls = [(f"lead-{i}", server.later(server.decide, "approve", approval, f"lead-{i}"))
                     for i, server in enumerate(service.servers * 2)]
            database.wait_for_queue(len(calls))
        decisions = [(who, "approve", approval, call.result()) for who, call in calls]
        if all(response.status_code == 409 for *_, response in decisions):  # refusing everyone is safe; one more try has to work
            decisions.append(("last", "approve", approval, service.servers[0].decide("approve", approval, "last")))
        assert check_one_decision(service.servers[0], ops, approval, decisions)["status"] == "executed"


@pytest.mark.parametrize("order", [("approve", "reject"), ("reject", "approve")], ids="-then-".join)
def test_approve_and_reject_at_once(service, database, ops, order):
    one, two = service.servers[:2]
    approval = one.create()
    with database.busy_row(approval):
        first = one.later(one.decide, order[0], approval, "first")
        database.wait_for_queue(1)
        second = two.later(two.decide, order[1], approval, "second")
        database.wait_for_queue(2)
    check_one_decision(one, ops, approval, [("first", order[0], approval, first.result()),
                                            ("second", order[1], approval, second.result())])


@pytest.mark.parametrize("edit_first", [True, False], ids=["edit-then-approve", "approve-then-edit"])
def test_edit_and_approve_at_once(service, database, ops, edit_first):
    one, two = service.servers[:2]
    approval = one.create()
    calls = {}
    with database.busy_row(approval):
        for waiting, name in enumerate(["edit", "approve"] if edit_first else ["approve", "edit"], 1):
            calls[name] = (one.later(one.edit, approval, to_revision=1) if name == "edit"
                           else two.later(two.decide, "approve", approval, "ravi"))
            database.wait_for_queue(waiting)
    edit, approve = calls["edit"].result(), calls["approve"].result()
    final = check_one_decision(one, ops, approval, [("ravi", "approve", approval, approve)])
    assert {edit.status_code, approve.status_code} != {200}, "both were told they won"
    if approve.status_code == 409:
        assert final["status"] == "pending" and final["args"]["to_revision"] == (1 if edit.status_code == 200 else 213)
        assert one.decide("approve", final, "ravi").status_code == 200  # a fresh look is enough
        assert ops.runs(approval) == [final["args"]]


@pytest.mark.parametrize("what", ["approve", "reject", "edit"])
def test_a_freeze_that_got_there_first(service, database, ops, what):
    server = service.servers[0]
    approval = server.create()
    with database.connect() as elsewhere, elsewhere.transaction():
        elsewhere.execute("UPDATE approvals SET status = 'rejected', decided_by = 'freeze', decided_at = now() WHERE id = %s",
                          (approval["id"],))
        call = (server.later(server.edit, approval, to_revision=1) if what == "edit"
                else server.later(server.decide, what, approval, "ravi"))
        database.wait_for_queue(1)
    assert 400 <= call.result().status_code < 500  # J1
    final = server.get(approval)
    assert (final["status"], final["decided_by"], final["args"]) == ("rejected", "freeze", approval["args"])
    assert ops.runs(approval) == []


@pytest.mark.parametrize("what", ["approve", "reject", "edit"])
def test_another_copy_that_already_finished(service, database, ops, what):
    """The call reads "pending". Before it can write, another copy approves and finishes everything."""
    server = service.servers[0]
    approval = server.create()
    with database.connect() as elsewhere, elsewhere.transaction():
        elsewhere.execute("UPDATE approvals SET status = 'approved', decided_by = 'nina', decided_at = now() WHERE id = %s",
                          (approval["id"],))
        elsewhere.execute("UPDATE approvals SET status = 'executed', outcome = 'done' WHERE id = %s", (approval["id"],))
        call = (server.later(server.edit, approval, to_revision=1) if what == "edit"
                else server.later(server.decide, what, approval, "ravi"))
        database.wait_for_queue(1)
    assert 400 <= call.result().status_code < 500  # J1
    final = server.get(approval)
    assert (final["status"], final["decided_by"], final["args"]) == ("executed", "nina", approval["args"])
    assert ops.runs(approval) == []


def test_a_freeze_that_came_second(service, database, ops):
    server = service.servers[0]
    approval = server.create()
    hold = ops.hold(approval, "before")
    call = server.later(server.decide, "approve", approval, "ravi")
    assert hold.reached.wait(20), "the approved action never started"
    freeze = server.later(database.freeze)
    time.sleep(1)  # long enough for the freeze to do any damage it can
    hold.release()
    freeze.result()
    check_one_decision(server, ops, approval, [("ravi", "approve", approval, call.result())])


def test_an_expiry_check_during_an_approval(service, database, ops):
    one, two = service.servers[:2]
    approval = one.create(ttl_seconds=3)
    hold = ops.hold(approval, "before")
    with database.busy_row(approval):
        approve = one.later(one.decide, "approve", approval, "ravi")  # in time
        database.wait_for_queue(1)
        time.sleep(3.2)
        look = two.later(two.get, approval)  # by now it looks expired
        database.wait_for_queue(2)
    look.result()
    while not (hold.reached.wait(0.1) or approve.done()):
        pass
    if hold.reached.is_set():  # the approval counted, so nobody may see it as expired while it runs
        assert two.get(approval)["status"] == "approved"
        hold.release()
    final = check_one_decision(one, ops, approval, [("ravi", "approve", approval, approve.result())])
    assert final["status"] in ("executed", "expired")  # either is fair, as long as everything agrees


# Promise 4: a server that dies


@pytest.mark.parametrize("when", ["before", "after"])
def test_recover_after_a_crash(service, ops, when):
    """The server is killed while the ops API has its request: before the action ran, or after."""
    doomed, healthy = service.start_server(), service.servers[0]
    approval, untouched = doomed.create(), healthy.create()
    hold = ops.hold(approval, when)
    doomed.later(doomed.decide, "approve", approval, "ravi")
    assert hold.reached.wait(20), "the approved action never started"
    doomed.kill()
    hold.drop()
    service.recover()
    service.recover()
    final = healthy.get(approval)
    assert final["status"] == "executed" and final["decided_by"] == "ravi" and final["outcome"]
    assert ops.runs(approval) == [approval["args"]]
    assert healthy.get(untouched)["status"] == "pending" and ops.runs(untouched) == []


def test_recover_while_a_healthy_server_is_still_working(service, ops):
    server = service.servers[0]
    approval = server.create()
    hold = ops.hold(approval, "before")
    approve = server.later(server.decide, "approve", approval, "ravi")
    assert hold.reached.wait(20), "the approved action never started"
    recovery = server.later(service.recover)
    time.sleep(2)  # long enough for a second run to show
    hold.release()
    recovery.result()
    check_one_decision(server, ops, approval, [("ravi", "approve", approval, approve.result())])


# Promise 5


def test_a_slow_action_does_not_hold_up_others(service, ops):
    slow = service.servers[0].create()
    hold = ops.hold(slow, "before")
    waiting = service.servers[0].later(service.servers[0].decide, "approve", slow, "ravi")
    assert hold.reached.wait(20), "the approved action never started"
    try:
        for server in service.servers[:2]:  # the same copy, and another one
            quick = server.create()
            done = server.later(server.decide, "approve", quick, "nina").result(timeout=10)
            assert done.status_code == 200 and done.json()["status"] == "executed"
            assert done.elapsed.total_seconds() < 3, "a quick approval waited for the slow one"  # J2
    finally:
        hold.release()
    check_one_decision(service.servers[0], ops, slow, [("ravi", "approve", slow, waiting.result())])


# All of it together


def test_a_busy_day(service, ops):
    """60 approvals, each with approvals, rejections, edits and reads landing at random, and
    recovery running in the background. No locks held by the test: this is the ordinary case."""
    pick = random.Random(20261227)
    day = []
    for _ in range(60):
        approval = service.servers[0].create()
        calls = [("ravi", "approve"), ("nina", "approve"), ("omar", "reject"), ("agent", "edit"), ("asha", "look")]
        pick.shuffle(calls)
        sent = []
        for who, what in calls:
            server = pick.choice(service.servers)
            sent.append((who, what, server.later(server.edit, approval, to_revision=1) if what == "edit"
                         else server.later(server.get, approval) if what == "look"
                         else server.later(server.decide, what, approval, who)))
        day.append((approval, sent))
    recovery = service.servers[0].later(service.recover)
    for approval, sent in day:
        decisions = [(who, what, approval, call.result()) for who, what, call in sent if what in ("approve", "reject")]
        edits = [call.result() for _, what, call in sent if what == "edit"]
        final = check_one_decision(service.servers[0], ops, approval, decisions)
        assert (edits[0].status_code == 200) if final["status"] == "pending" else (400 <= edits[0].status_code < 500)  # J1
    recovery.result()


@pytest.mark.parametrize("seed", [20270101, 20270102])
def test_two_more_busy_days(service, ops, seed, monkeypatch):
    """I1: the same busy day with other random choices. The first day above keeps its requests exactly as they were,
    so it can still be compared with the old grader. These two are new cases."""
    seeded = random.Random
    monkeypatch.setattr(random, "Random", lambda _: seeded(seed))
    test_a_busy_day(service, ops)
