"""A stand-in for the ops API, for local use: `python dev/fake_ops.py`. Prints every action it runs."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

answers: dict[str, dict] = {}


class Ops(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        call = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        key = self.headers.get("Idempotency-Key")
        if key is None or key not in answers:
            print("RUN", call["tool"], call["args"], flush=True)
            answer = {"ok": not call["args"].get("fail", False), "output": f"{call['tool']} done"}
            if key is not None:
                answers[key] = answer
        else:
            answer = answers[key]
        body = json.dumps(answer).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args) -> None:
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", 9000), Ops).serve_forever()
