#!/bin/bash
# Start PostgreSQL and the fake ops API for local work, and create the tables.
# Then: source dev/env.sh
set -euo pipefail
cd "$(dirname "$0")/.."

pg_ctlcluster 16 main start 2>/dev/null || true
until pg_isready -q; do sleep 0.2; done
su postgres -c "psql -qc \"CREATE ROLE approvals LOGIN PASSWORD 'dev'\"" 2>/dev/null || true
su postgres -c "createdb -O approvals approvals" 2>/dev/null || true

source dev/env.sh
python -m approvals migrate
pgrep -f dev/fake_ops.py >/dev/null || nohup python dev/fake_ops.py >/tmp/ops.log 2>&1 &
echo "PostgreSQL and the fake ops API are up. Actions are logged in /tmp/ops.log"
