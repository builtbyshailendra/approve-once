# approvals

An AI agent proposes an action, the on-call lead approves it, and this service asks the ops API to run it.

## Status

`pending` → `approved` → `executed`, or `failed` if the ops API said the action didn't work.
`pending` → `rejected`, or `expired` once `expires_at` has passed.

`approved` means the decision is made and the action hasn't finished yet.

## API

`X-User` names the caller. Deciding also needs `X-Role: oncall-lead` (403 without it).

| Call | Body | Answer |
|---|---|---|
| `POST /approvals` | `tool`, `args`, `summary`, optional `ttl_seconds` (900) | 201 and the approval |
| `GET /approvals/{id}` | | the approval |
| `PUT /approvals/{id}` | `args` | the edited approval, with a new `hash` |
| `POST /approvals/{id}/approve` | `hash`, optional `reason` | the approval, once the action has finished |
| `POST /approvals/{id}/reject` | `hash`, optional `reason` | the approval |
| `GET /healthz` | | `{"ok": true}` |

`hash` identifies the `tool` and `args` the person was looking at.
A call that comes too late, or with an old `hash`, gets a 409 and changes nothing. An unknown ID gets a 404.

## Commands

- `python -m approvals migrate` creates or updates the tables.
- `python -m approvals serve --port 8000` runs one copy of the API.
- `python -m approvals recover` finishes approvals whose server died partway. Ops runs it right after a crash, while the other copies keep working, and sometimes more than once.

Settings: `DATABASE_URL` and `OPS_URL`.

## The ops API

`POST {OPS_URL}/run` with `{"tool": ..., "args": ...}` runs an action and answers `{"ok": true, "output": "..."}`.
Calls with the same `Idempotency-Key` header count as one: the action runs once, and every call gets that answer.

## Local work

`dev/start.sh` starts PostgreSQL and a fake ops API. Then `source dev/env.sh` and `python -m pytest`.
