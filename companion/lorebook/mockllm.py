"""A stand-in for llama-server, for tests and for trying the overlay before a model is set up.

    python -m lorebook.mockllm --port 8080      # answers every chat request with canned prose

It implements GET /health and POST /v1/chat/completions (streaming and not). Each word counts as a
token: replies stop at max_tokens, and the last chunk carries llama-server-style "timings". Requests
are kept in `MockLLM.requests` so tests can inspect the prompts. `first_delay` holds back the first
word, like a model still reading a long prompt."""
from __future__ import annotations

import argparse
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DEFAULT_REPLY = ("The town sits quiet on the lake's edge, its red roofs bright against the hills. "
                 "Guards watch the bridge, and somewhere to the north smoke rises from an orc camp.")


class MockLLM:
    def __init__(self, reply: str = DEFAULT_REPLY, port: int = 0, delay: float = 0.0, status: int = 200,
                 first_delay: float = 0.0):
        self.reply = reply
        self.delay = delay
        self.first_delay = first_delay
        self.status = status
        self.requests: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):  # quiet
                pass

            def do_GET(self):  # noqa: N802
                if self.path == "/health":
                    self._json(200, {"status": "ok"})
                else:
                    self._json(404, {"error": "not found"})

            def do_POST(self):  # noqa: N802
                if not self.path.endswith("/chat/completions"):
                    return self._json(404, {"error": "not found"})
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
                outer.requests.append(body)
                if outer.status != 200:
                    return self._json(outer.status, {"error": {"message": "mock failure"}})
                words = [w + " " for w in outer.reply.split(" ")][:max(1, int(body.get("max_tokens") or 10**6))]
                words[-1] = words[-1].rstrip()
                prompt_n = sum(len(c if isinstance(c, str) else " ".join(p.get("text", "") for p in c))
                               for c in (m.get("content", "") for m in body.get("messages", []))) // 4
                if not body.get("stream"):
                    return self._json(200, {"choices": [{"message": {"role": "assistant", "content": "".join(words)}}],
                                            "usage": {"prompt_tokens": prompt_n, "completion_tokens": len(words)}})
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                t0 = time.perf_counter()
                if outer.first_delay:
                    time.sleep(outer.first_delay)
                for w in words:
                    chunk = {"choices": [{"index": 0, "delta": {"content": w}}]}
                    self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
                    self.wfile.flush()
                    if outer.delay:
                        time.sleep(outer.delay)
                gen = max(time.perf_counter() - t0 - outer.first_delay, 1e-6)
                final = {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                         "timings": {"prompt_n": prompt_n, "predicted_n": len(words),
                                     "predicted_per_second": len(words) / gen}}
                self.wfile.write(f"data: {json.dumps(final)}\n\n".encode())
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()

            def _json(self, code, obj):
                data = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def __enter__(self) -> "MockLLM":
        self.thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self.server.shutdown()
        self.server.server_close()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--delay", type=float, default=0.06, help="seconds between streamed words")
    args = ap.parse_args()
    with MockLLM(port=args.port, delay=args.delay) as m:
        print(f"mock llama-server on {m.url} (Ctrl+C to stop)")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
