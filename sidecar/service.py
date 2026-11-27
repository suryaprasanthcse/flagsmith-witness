"""Serve the gate's private verification endpoint."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path

from .verify import verify


def serve(host, port, invariants):
    class Handler(BaseHTTPRequestHandler):
        def reply(self, status, data):
            body = json.dumps(data, allow_nan=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self.reply(200 if self.path == "/health" else 404, {"ready": self.path == "/health"})

        def do_POST(self):
            if self.path != "/verify":
                self.reply(404, {"error": "unknown endpoint"})
                return
            try:
                count = int(self.headers["Content-Length"])
                if count < 1:
                    raise ValueError("Empty request")
                response = verify(json.loads(self.rfile.read(count)), invariants)
            except (KeyError, ValueError, TypeError):
                self.reply(400, {"error": "invalid verification input"})
            except Exception:
                self.reply(500, {"error": "verification failed"})
            else:
                self.reply(200, response)

        def log_message(self, *_):
            # The request body can contain environment keys and flag values.
            pass

    with HTTPServer((host, port), Handler) as listener:
        listener.serve_forever()


def main():
    source = Path(os.environ["WITNESS_INVARIANTS_FILE"])
    invariants = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(invariants, list):
        raise ValueError("Invariant file must be a JSON list")
    host = os.environ.get("WITNESS_HOST", "127.0.0.1")
    port = int(os.environ.get("WITNESS_PORT_INTERNAL", "8765"))
    serve(host, port, invariants)


if __name__ == "__main__":
    main()
