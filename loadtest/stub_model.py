"""A stand-in OpenAI-compatible model server for load tests: no real model, no key, a configurable delay.

It answers ``POST .../chat/completions`` the way CA Mode's providers do:

- the request router's call (``tool_choice`` names ``classify_request``) gets a ``general_finance`` tool call
  after ``--router-delay`` seconds, not streamed;
- every other call gets a short text answer with ``usage``; a streamed call (``"stream": true``) sends it as
  server-sent chunks spread over ``--delay`` seconds and ends with a usage chunk and ``[DONE]``, as OpenAI does
  with ``stream_options.include_usage``.

``GET /stats`` reports requests served and the most that were in flight at once, so a run shows whether
CA Mode's ``MODEL_CONCURRENCY_*`` held. ``POST /stats/reset`` clears it. Standard library only, one thread per
request, so its own concurrency never limits a test.

    python loadtest/stub_model.py --port 9100 --delay 4
"""

from __future__ import annotations

import argparse
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

ANSWER = ("An index fund holds the shares of an index in the same proportions, so it tracks the market at a low cost. "
          "Costs, tracking error and your horizon matter when you compare funds. "
          "This is not investment advice; consider consulting a qualified financial adviser.")
CHUNKS = 12


class Stats:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        self.in_flight = 0
        self.max_in_flight = 0
        self.requests = 0
        self.router_requests = 0

    def enter(self, router: bool) -> None:
        with self.lock:
            self.in_flight += 1
            self.requests += 1
            self.router_requests += router
            self.max_in_flight = max(self.max_in_flight, self.in_flight)

    def leave(self) -> None:
        with self.lock:
            self.in_flight -= 1

    def snapshot(self) -> dict[str, int]:
        with self.lock:
            return {"inFlight": self.in_flight, "maxInFlight": self.max_in_flight,
                    "requests": self.requests, "routerRequests": self.router_requests}


STATS = Stats()
SETTINGS = {"delay": 4.0, "router_delay": 0.5}


def usage(body: dict[str, Any]) -> dict[str, int]:
    prompt = sum(len(str(m.get("content") or "")) for m in body.get("messages") or []) // 4
    return {"prompt_tokens": prompt, "completion_tokens": len(ANSWER) // 4, "total_tokens": prompt + len(ANSWER) // 4}


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 256  # The default listen backlog (5) drops connections in a burst.


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        pass  # Quiet: a load test sends thousands of requests.

    def _json(self, status: int, payload: Any) -> None:
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        if self.path.rstrip("/").endswith("/stats"):
            self._json(200, STATS.snapshot() | {"delay": SETTINGS["delay"]})
        elif self.path.rstrip("/").endswith("/models"):
            self._json(200, {"data": [{"id": "stub", "object": "model"}]})
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        if self.path.rstrip("/").endswith("/stats/reset"):
            STATS.reset()
            self._json(200, STATS.snapshot())
            return
        if not self.path.rstrip("/").endswith("/chat/completions"):
            self._json(404, {"error": "not found"})
            return
        try:
            body = json.loads(raw)
        except ValueError:
            self._json(400, {"error": {"message": "invalid JSON"}})
            return
        choice = body.get("tool_choice")
        router = isinstance(choice, dict) and (choice.get("function") or {}).get("name") == "classify_request"
        STATS.enter(router)
        try:
            if router:
                time.sleep(SETTINGS["router_delay"])
                self._json(200, self._router_reply(body))
            elif body.get("stream"):
                self._stream(body)
            else:
                time.sleep(SETTINGS["delay"])
                self._json(200, {"id": "stub", "object": "chat.completion", "model": "stub", "usage": usage(body),
                                 "choices": [{"index": 0, "finish_reason": "stop",
                                              "message": {"role": "assistant", "content": ANSWER}}]})
        except (BrokenPipeError, ConnectionResetError):
            pass  # The app gave up (its deadline); nothing to send.
        finally:
            STATS.leave()

    def _router_reply(self, body: dict[str, Any]) -> dict[str, Any]:
        call = {"id": "call_route", "type": "function",
                "function": {"name": "classify_request", "arguments": json.dumps({"category": "general_finance"})}}
        return {"id": "stub", "object": "chat.completion", "model": "stub", "usage": usage(body),
                "choices": [{"index": 0, "finish_reason": "tool_calls",
                             "message": {"role": "assistant", "content": None, "tool_calls": [call]}}]}

    def _stream(self, body: dict[str, Any]) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        words = ANSWER.split(" ")
        size = -(-len(words) // CHUNKS)
        for start in range(0, len(words), size):
            time.sleep(SETTINGS["delay"] / CHUNKS)
            piece = " ".join(words[start:start + size]) + " "
            self._event({"id": "stub", "object": "chat.completion.chunk", "model": "stub",
                         "choices": [{"index": 0, "delta": {"content": piece}, "finish_reason": None}]})
        self._event({"id": "stub", "object": "chat.completion.chunk", "model": "stub",
                     "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})
        self._event({"id": "stub", "object": "chat.completion.chunk", "model": "stub", "choices": [], "usage": usage(body)})
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()

    def _event(self, payload: dict[str, Any]) -> None:
        self.wfile.write(b"data: " + json.dumps(payload).encode() + b"\n\n")
        self.wfile.flush()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--host", default="127.0.0.1", help="use 0.0.0.0 when the app runs in a container")
    parser.add_argument("--port", type=int, default=9100)
    parser.add_argument("--delay", type=float, default=4.0, help="seconds per answer (streamed over this time)")
    parser.add_argument("--router-delay", type=float, default=0.5, help="seconds per routing call")
    args = parser.parse_args()
    SETTINGS.update(delay=args.delay, router_delay=args.router_delay)
    server = Server((args.host, args.port), Handler)
    print(f"stub model on http://{args.host}:{args.port}/v1 (answer {args.delay} s, router {args.router_delay} s)", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
