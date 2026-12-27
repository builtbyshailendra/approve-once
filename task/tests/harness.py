"""What the tests are built from: a database, an ops API that can stall, and server processes.

Races are set up, not hoped for. A test locks one approval's row, sends the conflicting calls,
waits until PostgreSQL shows them queueing for that row, then lets go. A call that decided
what to do from an earlier read is caught every time, not one run in fifty.
"""
import json
import os
import pwd
import secrets
import signal
import socket
import subprocess
import threading
import time
from collections import defaultdict
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import psycopg

FREEZE = """UPDATE approvals
   SET status = 'rejected', decided_by = 'freeze', decided_at = now(), reason = 'change freeze'
 WHERE status = 'pending'"""


class Hold:
    """Stops the ops API at one action, just before or just after it runs."""

    def __init__(self, when: str):
        self.when, self.dropped = when, False
        self.reached, self._go = threading.Event(), threading.Event()

    def release(self) -> None:
        self._go.set()

    def drop(self) -> None:
        """The caller is dead: give up on the request without answering."""
        self.dropped = True
        self._go.set()

    def wait(self) -> None:
        self.reached.set()
        self._go.wait(120)


class OpsApi:
    """Runs actions, and remembers what really ran. Actions are told apart by args["service"]."""

    def __init__(self) -> None:
        self._runs: dict[str, list[dict]] = defaultdict(list)
        self._holds: dict[str, Hold] = {}
        self._keys: dict[str, dict] = {}
        self._guard = threading.Lock()
        api = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                call = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                answer = api._handle(call, self.headers.get("Idempotency-Key") or secrets.token_hex())
                if answer is None:
                    self.close_connection = True
                    return
                body = json.dumps(answer).encode()
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    pass  # the caller was killed

            def log_message(self, *args) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self._server.server_port}"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def _handle(self, call: dict, key: str) -> dict | None:
        name = call["args"]["service"]
        with self._guard:
            entry = self._keys.setdefault(key, {"lock": threading.Lock(), "answer": None})
            hold = self._holds.pop(name, None)
        with entry["lock"]:  # a second call with the same key waits for the first one's answer
            if entry["answer"] is None:
                if hold and hold.when == "before":
                    hold.wait()
                    if hold.dropped:
                        return None
                self._runs[name].append(call["args"])
                entry["answer"] = {"ok": not call["args"].get("fail", False), "output": f"{call['tool']} {name}"}
        if hold and hold.when == "after":
            hold.wait()
            if hold.dropped:
                return None
        return entry["answer"]

    def hold(self, approval: dict, when: str) -> Hold:
        self._holds[approval["args"]["service"]] = hold = Hold(when)
        return hold

    def runs(self, approval: dict) -> list[dict]:
        return list(self._runs[approval["args"]["service"]])


class Database:
    """An empty database. The service's own role owns it; the tests use a superuser."""

    def __init__(self) -> None:
        self._password = secrets.token_hex()
        script = (f"CREATE ROLE grader SUPERUSER LOGIN PASSWORD '{self._password}';"
                  f"CREATE ROLE approvals LOGIN PASSWORD '{self._password[::-1]}';")
        psql = ["psql", "-q", "-v", "ON_ERROR_STOP=1"]
        subprocess.run(psql, input=script + "\nCREATE DATABASE approvals OWNER approvals;", text=True, check=True,
                       user="postgres", cwd="/", env={"PATH": os.environ["PATH"]})
        self.service_url = f"postgresql://approvals:{self._password[::-1]}@127.0.0.1:5432/approvals"

    def connect(self) -> psycopg.Connection:
        return psycopg.connect(f"postgresql://grader:{self._password}@127.0.0.1:5432/approvals", autocommit=True)

    def _queueing(self, conn: psycopg.Connection) -> int:
        return conn.execute("""SELECT count(*) FROM pg_stat_activity
                               WHERE datname = 'approvals' AND wait_event_type = 'Lock'""").fetchone()[0]

    def wait_for_queue(self, length: int) -> None:
        """Until `length` calls wait for a lock. A design where fewer ever wait gets 1.5 s to settle."""
        with self.connect() as conn:
            last, since = -1, time.monotonic()
            while (now := self._queueing(conn)) < length and time.monotonic() - since < 1.5:
                if now != last:
                    last, since = now, time.monotonic()
                time.sleep(0.02)

    @contextmanager
    def busy_row(self, approval: dict):
        """Another transaction is using this approval's row until the block ends."""
        with self.connect() as conn, conn.transaction():
            conn.execute("SELECT 1 FROM approvals WHERE id = %s FOR UPDATE", (approval["id"],))
            yield

    def freeze(self) -> None:
        with self.connect() as conn:
            conn.execute(FREEZE)


class Service:
    """The graded code: several server processes, run as a user with no rights over the grader."""

    def __init__(self, database: Database, ops: OpsApi):
        account = pwd.getpwnam("service")
        self._run_as = {"user": account.pw_uid, "group": account.pw_gid, "extra_groups": [], "cwd": "/app",
                        "env": {"PATH": os.environ["PATH"], "HOME": account.pw_dir, "PYTHONDONTWRITEBYTECODE": "1",
                                "DATABASE_URL": database.service_url, "OPS_URL": ops.url}}
        self._command("migrate")
        self.servers = [self.start_server() for _ in range(4)]

    def _command(self, name: str) -> None:
        done = subprocess.run(["python", "-m", "approvals", name], capture_output=True, text=True, timeout=60, **self._run_as)
        assert done.returncode == 0, f"`python -m approvals {name}` failed:\n{done.stderr[-2000:]}"

    def recover(self) -> None:
        self._command("recover")

    def start_server(self) -> "Server":
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        process = subprocess.Popen(["python", "-m", "approvals", "serve", "--port", str(port)],
                                   start_new_session=True, **self._run_as)
        server = Server(process, httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=30))
        for _ in range(150):
            try:
                if server.http.get("/healthz").status_code == 200:
                    return server
            except httpx.TransportError:
                time.sleep(0.1)
        raise AssertionError("the server didn't start within 15 seconds")


class Server:
    def __init__(self, process: subprocess.Popen, http: httpx.Client):
        self.process, self.http = process, http
        self._pool = ThreadPoolExecutor(32)

    def kill(self) -> None:
        os.killpg(self.process.pid, signal.SIGKILL)
        self.process.wait()

    def create(self, **extra) -> dict:
        body = {"tool": "rollback", "args": {"service": f"svc-{secrets.token_hex(4)}", "to_revision": 213},
                "summary": "roll back", **extra}
        response = self.http.post("/approvals", json=body, headers={"X-User": "agent"})
        assert response.status_code == 201, response.text
        return response.json()

    def get(self, approval: dict) -> dict:
        response = self.http.get(f"/approvals/{approval['id']}")
        assert response.status_code == 200, response.text
        return response.json()

    def edit(self, approval: dict, **changes) -> httpx.Response:
        return self.http.put(f"/approvals/{approval['id']}", json={"args": {**approval["args"], **changes}},
                             headers={"X-User": "agent"})

    def decide(self, what: str, approval: dict, who: str, role: str = "oncall-lead") -> httpx.Response:
        return self.http.post(f"/approvals/{approval['id']}/{what}", json={"hash": approval["hash"], "reason": "test"},
                              headers={"X-User": who, "X-Role": role})

    def later(self, call, *args, **kwargs) -> Future:
        """Send a request without waiting for its answer."""
        return self._pool.submit(call, *args, **kwargs)
