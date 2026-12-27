"""One request at a time. Run `dev/start.sh`, `source dev/env.sh`, then `python -m pytest`."""
import pytest
from fastapi.testclient import TestClient

from approvals.api import app

client = TestClient(app)
LEAD = {"X-User": "ravi", "X-Role": "oncall-lead"}


def ask(**extra) -> dict:
    body = {"tool": "rollback", "args": {"service": "shipping", "to_revision": 213}, "summary": "roll back shipping", **extra}
    response = client.post("/approvals", json=body, headers={"X-User": "agent"})
    assert response.status_code == 201
    return response.json()


def decide(approval: dict, what: str, headers=LEAD):
    return client.post(f"/approvals/{approval['id']}/{what}", json={"hash": approval["hash"]}, headers=headers)


def test_approve_runs_the_action():
    done = decide(ask(), "approve")
    assert done.status_code == 200 and done.json()["status"] == "executed" and done.json()["decided_by"] == "ravi"


def test_reject():
    assert decide(ask(), "reject").json()["status"] == "rejected"


@pytest.mark.parametrize("first", ["approve", "reject"])
def test_a_decided_approval_cannot_be_decided_again(first):
    approval = ask()
    decide(approval, first)
    assert decide(approval, "approve").status_code == 409


def test_only_the_lead_decides():
    assert decide(ask(), "approve", {"X-User": "asha", "X-Role": "engineer"}).status_code == 403


def test_an_edited_request_needs_a_fresh_look():
    approval = ask()
    client.put(f"/approvals/{approval['id']}", json={"args": {"service": "shipping", "to_revision": 1}}, headers=LEAD)
    assert decide(approval, "approve").status_code == 409


def test_an_expired_approval_cannot_be_approved():
    assert decide(ask(ttl_seconds=0), "approve").status_code == 409
