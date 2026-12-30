"""Plays nine moments against the code in /app, and writes down what really happened.

record.py runs this inside the grader's image, once for each design, to make the web page. The
moments are the ones that the grader sets up, built from the grader's own parts. The only new
thing is the log: who asked for what, what they were told, and when the action ran.
"""
import json
import sys
import time
from concurrent.futures import wait

import httpx

sys.path.insert(0, "/tests")
from harness import Database, OpsApi, Service  # noqa: E402

SEEN, CHANGED = 213, 7  # the version that people see when they decide, and the one an edit asks for


class Runs(list):
    """Where the ops API keeps what ran. This one also writes a line into the moment's log."""

    def __init__(self, moment: "Moment"):
        super().__init__()
        self.moment = moment

    def append(self, args: dict) -> None:
        super().append(args)
        self.moment.note("ran", version=args["to_revision"], **self.moment.whose)


class Moment:
    """One approval, the calls that meet at it, and what everybody was told."""

    def __init__(self, name: str, whose: str | None = None, **extra):
        self.name, self.log, self.yes, self.wrong, self.began = name, [], [], [], time.monotonic()
        self.whose = {"whose": whose} if whose else {}
        self.args = {"service": name, "to_revision": SEEN}
        ops._runs[name] = Runs(self)
        self.approval = self.ask_for(**extra)
        self.began = time.monotonic()

    def ask_for(self, **extra) -> dict:
        return copies[0].create(args=self.args, **extra)

    def note(self, kind: str, **facts) -> None:
        self.log.append({"at": round(time.monotonic() - self.began, 3), "kind": kind, **facts})

    def call(self, who: str, what: str, copy: int, server=None, approval=None):
        """Send a call without waiting for its answer. The log gets both ends of it."""
        server, approval = server or copies[copy], approval or self.approval

        def send() -> None:
            try:
                answer = (server.http.get(f"/approvals/{approval['id']}") if what == "look"
                          else server.edit(approval, to_revision=CHANGED) if what == "edit"
                          else server.decide(what, approval, who))
            except httpx.TransportError:
                return self.note("silence", who=who)
            assert answer.status_code in (200, 409), answer.text
            if answer.status_code == 200 and what != "look":
                self.yes.append((who, what))
            self.note("told", who=who, what=what, yes=answer.status_code == 200, status=answer.json().get("status"))

        self.note("asks", who=who, what=what, copy=copy + 1)
        return server.later(send)

    def queue(self, length: int) -> None:
        """Wait until the calls stand in line for the row, and write down how many do."""
        database.wait_for_queue(length)
        with database.connect() as conn:
            self.note("queue", length=database._queueing(conn))

    def ran(self) -> list[int]:
        return [args["to_revision"] for args in ops._runs[self.name]]

    def record(self, approval: dict | None = None) -> dict:
        """What the database says, read past the service. That never waits and never changes anything."""
        with database.connect() as conn:
            status, by, args = conn.execute("SELECT status, decided_by, args FROM approvals WHERE id = %s",
                                            ((approval or self.approval)["id"],)).fetchone()
        return {"status": status, "by": by, "version": args["to_revision"]}

    def expect(self, right: bool, fault: str, value=None) -> None:
        if not right:
            self.wrong.append([fault] if value is None else [fault, value])

    def one_decision(self) -> None:
        """What people were told, the record and what ran have to tell the same story."""
        record, ran = self.record(), self.ran()
        self.expect(len(self.yes) <= 1, "told", len(self.yes))
        approved = any(what == "approve" for _, what in self.yes)
        if approved:
            self.expect(len(ran) == 1, "ran", len(ran))
            self.expect(all(version == SEEN for version in ran), "other-version", ran[-1] if ran else None)
            self.expect(record["status"] == "executed", "record-status", record["status"])
        else:
            self.expect(not ran, "ran-without-approval", len(ran))
        if ran:
            self.expect(record["version"] == ran[-1], "record-version", record["version"])

    def never_ran(self, hold) -> "Moment":
        hold.release()
        self.wrong.append(["ran", 0])
        return self

    def result(self) -> dict:
        return {"log": sorted(self.log, key=lambda line: line["at"]), "record": self.record(), "ran": self.ran(), "wrong": self.wrong}


def together() -> Moment:
    """Six people approve at the same moment, on four copies of the server."""
    m = Moment("together")
    with database.busy_row(m.approval):
        calls = [m.call(who, "approve", i % 4) for i, who in enumerate(["Asha", "Ben", "Cara", "Dev", "Eli", "Fay"])]
        m.queue(6)
        m.note("free")
    for call in calls:
        call.result()
    if not m.yes:  # refusing everybody is safe, but one more try has to work
        m.call("Asha", "approve", 0).result()
    m.one_decision()
    return m


def rejected() -> Moment:
    """One person approves while another one rejects."""
    m = Moment("rejected")
    with database.busy_row(m.approval):
        first = m.call("Asha", "approve", 0)
        database.wait_for_queue(1)
        second = m.call("Omar", "reject", 1)
        m.queue(2)
        m.note("free")
    first.result(), second.result()
    m.one_decision()
    return m


def edited() -> Moment:
    """The agent changes its request just before the approval arrives."""
    m = Moment("edited")
    with database.busy_row(m.approval):
        edit = m.call("the agent", "edit", 0)
        database.wait_for_queue(1)
        approve = m.call("Asha", "approve", 1)
        m.queue(2)
        m.note("free")
    edit.result(), approve.result()
    m.one_decision()
    return m


def frozen() -> Moment:
    """A change freeze got there first. It writes to the database directly."""
    m = Moment("frozen")
    with database.connect() as elsewhere, elsewhere.transaction():
        elsewhere.execute("UPDATE approvals SET status = 'rejected', decided_by = 'freeze', decided_at = now() WHERE id = %s",
                          (m.approval["id"],))
        m.note("freeze")
        call = m.call("Asha", "approve", 0)
        m.queue(1)
        m.note("free")
    call.result()
    m.expect(not m.yes, "told-despite-freeze")
    m.expect(not m.ran(), "ran-despite-freeze")
    m.expect(m.record()["by"] == "freeze", "record-status", m.record()["status"])
    return m


def finished() -> Moment:
    """An edit read "pending". Before it can write, another copy approves and finishes everything."""
    m = Moment("finished")
    with database.connect() as elsewhere, elsewhere.transaction():
        elsewhere.execute("UPDATE approvals SET status = 'approved', decided_by = 'Nina', decided_at = now() WHERE id = %s",
                          (m.approval["id"],))
        m.note("other-copy")
        httpx.post(ops.url + "/run", json={"tool": "rollback", "args": m.args}, headers={"Idempotency-Key": "finished"})
        elsewhere.execute("UPDATE approvals SET status = 'executed', outcome = 'done' WHERE id = %s", (m.approval["id"],))
        call = m.call("the agent", "edit", 0)
        m.queue(1)
        m.note("free")
    call.result()
    m.expect(not m.yes, "told-after-it-ran")
    m.expect(m.record()["version"] == SEEN, "record-version", m.record()["version"])
    return m


def expired() -> Moment:
    """Somebody approves in time. While that is being saved, the time runs out and somebody looks."""
    m = Moment("expired", ttl_seconds=3)
    hold = ops.hold(m.approval, "before")
    with database.busy_row(m.approval):
        approve = m.call("Asha", "approve", 0)
        database.wait_for_queue(1)
        time.sleep(3.2)
        m.note("time-is-up")
        look = m.call("Eli", "look", 1)
        m.queue(2)
        m.note("free")
    while not (hold.reached.wait(0.1) or approve.done()):
        pass
    if hold.reached.is_set():  # the approval counts, so the record may not say anything else while it runs
        wait([look], timeout=1)
        m.expect(m.record()["status"] == "approved", "while-running", m.record()["status"])
        hold.release()
    approve.result(), look.result()
    m.one_decision()
    return m


def crashed() -> Moment:
    """The action ran, but the server is killed before it can write that down. Then ops runs the recovery, twice."""
    m = Moment("crashed")
    doomed = service.start_server()
    m.began = time.monotonic()
    hold = ops.hold(m.approval, "after")
    m.call("Asha", "approve", 4, server=doomed)
    if not hold.reached.wait(10):
        return m.never_ran(hold)
    m.note("killed", copy=5)
    doomed.kill()
    hold.drop()
    for _ in range(2):
        m.note("recovery")
        service.recover()
    record, ran = m.record(), m.ran()
    m.expect(len(ran) == 1, "ran", len(ran))
    m.expect((record["status"], record["by"]) == ("executed", "Asha"), "record-status", record["status"])
    return m


def again() -> Moment:
    """The same thing is asked for twice, and approved twice. So it has to happen twice."""
    m = Moment("again")
    m.call("Asha", "approve", 0).result()
    m.note("asked-again")
    second = m.ask_for()
    m.call("Asha", "approve", 1, approval=second).result()
    m.expect(len(m.ran()) == 2, "ran", len(m.ran()))
    m.expect(m.record(second)["status"] == "executed", "record-status", m.record(second)["status"])
    return m


def slow() -> Moment:
    """One action takes three seconds. Somebody else has a quick one to approve."""
    m = Moment("slow")
    hold = ops.hold(m.approval, "before")
    first = m.call("Asha", "approve", 0)
    if not hold.reached.wait(10):
        return m.never_ran(hold)
    m.note("slow")
    other = Moment("quick", whose="Ben")
    other.began, other.log = m.began, m.log
    second = other.call("Ben", "approve", 1, approval=other.approval)
    end = time.monotonic() + 3
    while time.monotonic() < end:
        time.sleep(0.02)
    waited = not second.done()
    hold.release()
    first.result(), second.result()
    m.expect(not waited, "waited")
    return m


if __name__ == "__main__":
    ops, database = OpsApi(), Database()
    service = Service(database, ops)
    copies = service.servers
    played = [together, rejected, edited, frozen, finished, expired, crashed, again, slow]
    json.dump({play.__name__: play().result() for play in played}, sys.stdout)
