#!/bin/bash
# Grade /app/approvals. The reward starts at 0, so a crash in here counts as a failure.
mkdir -p /logs/verifier
chmod 700 /logs/verifier
echo 0 > /logs/verifier/reward.txt

chown -R root:root /app && chmod -R a+rX,go-w /app

# A throwaway database server: speed matters here, surviving a power cut doesn't.
printf "fsync = off\nmax_connections = 300\n" > /etc/postgresql/16/main/conf.d/grader.conf
pg_ctlcluster 16 main start
for _ in $(seq 50); do pg_isready -q && break; sleep 0.2; done

cd /tests
timeout 600 python -I -m pytest -c /dev/null --rootdir /tests -p no:cacheprovider -rA \
  --ctrf /logs/verifier/ctrf.json /tests/test_outputs.py
result=$?

pkill -KILL -u service
if [ "$result" -eq 0 ]; then
  echo 1 > /logs/verifier/reward.txt
fi
