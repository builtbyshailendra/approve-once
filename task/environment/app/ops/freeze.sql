-- Change freeze: reject everything that nobody has decided yet.
-- Ops runs this straight against the production database, from their own machine.
UPDATE approvals
   SET status = 'rejected', decided_by = 'freeze', decided_at = now(), reason = 'change freeze'
 WHERE status = 'pending';
