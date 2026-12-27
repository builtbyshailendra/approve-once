# The grader's own image. Only /app/approvals is copied in from the agent's container.
FROM ubuntu:24.04

RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates postgresql-16 procps python3 python3-venv \
 && pg_conftool 16 main set port 5432 \
 && rm -rf /var/lib/apt/lists/*

ENV PATH=/opt/venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1
COPY requirements.txt /tmp/requirements.txt
RUN python3 -m venv /opt/venv && pip install --no-cache-dir -r /tmp/requirements.txt

# The graded code runs as this user, which can't read the tests or write the reward.
RUN useradd --system --create-home --shell /usr/sbin/nologin service

COPY . /tests/
RUN chmod 700 /tests && chmod +x /tests/test.sh && mkdir -p /app
WORKDIR /app
