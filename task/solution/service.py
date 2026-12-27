"""The approval rules. Every change this service makes to an approval happens in this file.

A pending approval changes only through an UPDATE that also checks that it is still pending.
PostgreSQL makes a second caller wait for the row and then check again, so exactly one caller
wins, whichever copy of the server it is on, and even against ops/freeze.sql.
"""
import hashlib
import json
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
        conn.execute("UPDATE approvals SET status = 'expired' WHERE id = %s AND status = 'pending' AND expires_at <= now()",
                     (approval_id,))
        approval = conn.execute("SELECT * FROM approvals WHERE id = %s", (approval_id,)).fetchone()
    if approval is None:
        raise NotFound(f"no approval {approval_id}")
    return approval


def edit(approval_id: int, args: dict) -> dict:
    """Change what is being asked for. The hash changes with it."""
    tool = get(approval_id)["tool"]  # never changes
    with connect() as conn:
        edited = conn.execute(
            """UPDATE approvals SET args = %s, hash = %s
               WHERE id = %s AND status = 'pending' AND expires_at > now() RETURNING *""",
            (Jsonb(args), content_hash(tool, args), approval_id)).fetchone()
    return edited or _refuse(approval_id)


def approve(approval_id: int, user: str, seen_hash: str, reason: str) -> dict:
    return _run(_decide(approval_id, "approved", user, seen_hash, reason))


def reject(approval_id: int, user: str, seen_hash: str, reason: str) -> dict:
    return _decide(approval_id, "rejected", user, seen_hash, reason)


def recover() -> list[int]:
    """Finish approvals whose server died before the action was done."""
    with connect() as conn:
        stuck = conn.execute("SELECT * FROM approvals WHERE status = 'approved' ORDER BY id").fetchall()
    for approval in stuck:
        _run(approval)
    return [approval["id"] for approval in stuck]


def _decide(approval_id: int, status: str, user: str, seen_hash: str, reason: str) -> dict:
    with connect() as conn:
        decided = conn.execute(
            """UPDATE approvals SET status = %s, decided_by = %s, decided_at = now(), reason = %s
               WHERE id = %s AND status = 'pending' AND hash = %s AND expires_at > now() RETURNING *""",
            (status, user, reason, approval_id, seen_hash)).fetchone()
    return decided or _refuse(approval_id)


def _refuse(approval_id: int):
    approval = get(approval_id)
    if approval["status"] == "pending":
        raise Conflict("the request changed after you saw it; review it again")
    raise Conflict(f"approval {approval_id} is already {approval['status']}")


def _run(approval: dict) -> dict:
    """Run a decided approval. Safe to repeat: the key is the same every time, so the ops API runs
    the action once, however many servers and recoveries ask for it."""
    key = f"approval-{approval['id']}-{approval['hash']}"
    worked, output = ops.run(approval["tool"], approval["args"], key)
    with connect() as conn:
        conn.execute("UPDATE approvals SET status = %s, outcome = %s WHERE id = %s AND status = 'approved'",
                     ("executed" if worked else "failed", output, approval["id"]))
    return get(approval["id"])
