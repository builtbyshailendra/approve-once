CREATE TABLE IF NOT EXISTS approvals (
  id           bigserial PRIMARY KEY,
  tool         text NOT NULL,
  args         jsonb NOT NULL,
  hash         text NOT NULL,          -- of tool + args: what the approver saw
  summary      text NOT NULL,
  requested_by text NOT NULL,
  status       text NOT NULL DEFAULT 'pending'
               CHECK (status IN ('pending', 'approved', 'rejected', 'expired', 'executed', 'failed')),
  created_at   timestamptz NOT NULL DEFAULT now(),
  expires_at   timestamptz NOT NULL,
  decided_by   text,
  decided_at   timestamptz,
  reason       text,
  outcome      text                    -- what the ops API answered
);
