"""The approval rules. Every change this service makes to an approval happens in this file."""
import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone

from psycopg.types.json import Jsonb

from approvals import ops
from approvals.db import connect


class NotFound(Exception):
    pass


class Conflict(Exception):
    pass


def content_hash(tool: str, args: dict) -> str:
    return hashlib.sha256(json.dumps([tool, args], sort_keys=True).encode()).hexdigest()[:16]


def create(tool: str, args: dict, summary: str, requested_by: str, ttl_seconds: float) -> dict:
    expires_at = datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds)
    with connect() as conn:
        return conn.execute(
            """INSERT INTO approvals (tool, args, hash, summary, requested_by, expires_at)
               VALUES (%s, %s, %s, %s, %s, %s) RETURNING *""",
            (tool, Jsonb(args), content_hash(tool, args), summary, requested_by, expires_at),
        ).fetchone()


def get(approval_id: int) -> dict:
    with connect() as conn:
        approval = conn.execute("SELECT * FROM approvals WHERE id = %s", (approval_id,)).fetchone()
        if approval is None:
            raise NotFound(f"no approval {approval_id}")
        if approval["status"] == "pending" and approval["expires_at"] <= datetime.now(timezone.utc):
            conn.execute("UPDATE approvals SET status = 'expired' WHERE id = %s", (approval_id,))
            approval["status"] = "expired"
        return approval


def edit(approval_id: int, args: dict) -> dict:
    """Change what is being asked for. The hash changes with it."""
    approval = get(approval_id)
    _must_be_pending(approval)
    with connect() as conn:
        conn.execute("UPDATE approvals SET args = %s, hash = %s WHERE id = %s",
                     (Jsonb(args), content_hash(approval["tool"], args), approval_id))
    return get(approval_id)


def approve(approval_id: int, user: str, seen_hash: str, reason: str) -> dict:
    _decide(approval_id, "approved", user, seen_hash, reason)
    return _run(approval_id)


def reject(approval_id: int, user: str, seen_hash: str, reason: str) -> dict:
    _decide(approval_id, "rejected", user, seen_hash, reason)
    return get(approval_id)


def recover() -> list[int]:
    """Finish approvals whose server died before the action was done."""
    with connect() as conn:
        stuck = conn.execute("SELECT id FROM approvals WHERE status = 'approved' ORDER BY id").fetchall()
    for row in stuck:
        _run(row["id"])
    return [row["id"] for row in stuck]


def _must_be_pending(approval: dict) -> None:
    if approval["status"] != "pending":
        raise Conflict(f"approval {approval['id']} is already {approval['status']}")


def _decide(approval_id: int, status: str, user: str, seen_hash: str, reason: str) -> None:
    approval = get(approval_id)
    _must_be_pending(approval)
    if approval["hash"] != seen_hash:
        raise Conflict("the request changed after you saw it; review it again")
    with connect() as conn:
        conn.execute("UPDATE approvals SET status = %s, decided_by = %s, decided_at = now(), reason = %s WHERE id = %s",
                     (status, user, reason, approval_id))


def _run(approval_id: int) -> dict:
    approval = get(approval_id)
    worked, output = ops.run(approval["tool"], approval["args"], key=str(uuid.uuid4()))
    with connect() as conn:
        conn.execute("UPDATE approvals SET status = %s, outcome = %s WHERE id = %s",
                     ("executed" if worked else "failed", output, approval_id))
    return get(approval_id)
