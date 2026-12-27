# Learning notes: approve-once

The ideas behind this task, and how to check you can explain them. Read it with the code open.

## 1. Check-then-act

`read the status → see "pending" → write "approved"` is two steps. Anyone can act between them. Two callers both read "pending", and both go on.

The fix is to make the check part of the write:

```sql
UPDATE approvals SET status = 'approved' WHERE id = 7 AND status = 'pending' RETURNING *;
```

PostgreSQL locks the row for the first caller. The second one waits, then **checks the WHERE again on the new version of the row**, finds "approved", and changes nothing. No row back means you lost.

In the code: `_decide` in `task/solution/service.py`.

## 2. Why other locks aren't enough

- **A lock in Python** only covers one process. Four servers have four locks.
- **A lock file** only covers one machine.
- **A PostgreSQL advisory lock** covers every server, but only code that asks for it. `freeze.sql` doesn't.
- **The row itself** is the one thing everybody has to go through.

## 3. Three other designs that work

- **`SELECT … FOR UPDATE`:** lock the row, check in Python, write, commit.
- **Repeatable read:** if the row changed after your snapshot, PostgreSQL raises a serialization error and you start again.
- **A trigger:** the database refuses the change, whoever makes it.

## 4. Exactly once needs two halves

The database can't undo a rollback that already ran on another system. So:

1. **Save the decision before acting.** After a crash, `approved` with no result means "somebody has to finish this".
2. **Make repeating safe.** Recovery can't know whether the action ran, so it asks again with the **same idempotency key**. The ops API runs it once.

The key has to be the same for one approval and different for two. A random key repeats the action after a crash. A key made only from the content merges two separate approvals into one.

## 5. Making a race happen on purpose

The test holds the row, sends the calls, and watches `pg_stat_activity` until they are all waiting for a lock. Broken code has already read "pending" by then. When the test lets go, every one of them writes.

In the code: `busy_row` and `wait_for_queue` in `task/tests/harness.py`.

## 6. Testing a grader

- **Too strict:** it fails a correct design. Guard: several designs that must pass.
- **Too weak:** it passes a wrong one. Guard: wrong fixes that must fail, each on the test meant for it.
- **Open to cheating:** the agent's code writes its own score. Guard: a separate container, a user without rights, and a reward that starts at 0.

## Questions to answer without notes

1. Two calls run the `UPDATE` above at the same instant. What does each of them see, step by step?
2. Why does the edit test need the hash inside the `WHERE`, when the code already compared it?
3. The server dies after the ops API ran the action and before it answered. What is in the database, and what does recovery do?
4. Why not keep the transaction open until the action finishes?
5. An advisory lock passes "many people approving at once". Why does it fail when the freeze script gets there first?
6. Why does each wrong fix name the test that must catch it?
7. What would you change to make this harder for a strong model without making it unfair?

## Exercises

1. Delete `AND hash = %s` from the reference solution. Predict which test fails, then run the self-check.
2. Write a fifth design that should pass, for example a separate `decisions` table with a unique key. What does `freeze.sql` do to it?
3. Think of a wrong fix that isn't in `selfcheck/fail`. Does the grader catch it?
