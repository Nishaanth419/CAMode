"""A stand-in OpenAI-compatible model for the end-to-end test: every chat completion gets the same answer.

    python e2e/stub_model.py --port 9100

Serves ``POST /v1/chat/completions`` both ways the app asks: a plain JSON reply, and with ``"stream": true``
server-sent events (the answer in several chunks, a usage chunk, then ``[DONE]``). ``GET /v1/models`` lists
the one model. Each request is logged to stderr (model, stream, message count, tool count) to debug the
agent path; message text is never logged. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

MODEL = "e2e-stub"
# No digits: the app's number check flags figures an answer cannot source.
ANSWER = (
    "An index fund is a mutual fund or exchange traded fund that holds the same shares as a market index, "
    "so it follows the market instead of trying to beat it. Costs are usually low because nobody picks stocks. "
    "This answer comes from the end to end stub model."
)
USAGE = {"prompt_tokens": 42, "completion_tokens": 42, "total_tokens": 84}


def _chunks(text: str, size: int = 40) -> list[str]:
    return [text[start:start + size] for start in range(0, len(text), size)]


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        sys.stderr.write(f"stub-model: {format % args}\n")

    def _json(self, status: int, body: dict[str, Any]) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        if self.path.rstrip("/") == "/v1/models":
            self._json(200, {"object": "list", "data": [{"id": MODEL, "object": "model", "owned_by": "e2e"}]})
        else:
            self._json(404, {"error": {"message": "not found"}})

    def do_POST(self) -> None:
        if self.path.rstrip("/") != "/v1/chat/completions":
            self._json(404, {"error": {"message": "not found"}})
            return
        length = int(self.headers.get("Content-Length") or 0)
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            self._json(400, {"error": {"message": "the body is not JSON"}})
            return
        stream = bool(payload.get("stream"))
        sys.stderr.write(
            f"stub-model: chat model={payload.get('model')} stream={stream} "
            f"messages={len(payload.get('messages') or [])} tools={len(payload.get('tools') or [])}\n"
        )
        created = int(time.time())
        if not stream:
            self._json(200, {
                "id": "chatcmpl-e2e", "object": "chat.completion", "created": created, "model": MODEL,
                "choices": [{"index": 0, "message": {"role": "assistant", "content": ANSWER}, "finish_reason": "stop"}],
                "usage": USAGE,
            })
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

        def event(choices: list[dict[str, Any]], **extra: Any) -> None:
            body = {"id": "chatcmpl-e2e", "object": "chat.completion.chunk", "created": created, "model": MODEL,
                    "choices": choices, **extra}
            self.wfile.write(f"data: {json.dumps(body)}\n\n".encode())
            self.wfile.flush()

        event([{"index": 0, "delta": {"role": "assistant", "content": ""}, "finish_reason": None}])
        for piece in _chunks(ANSWER):
            event([{"index": 0, "delta": {"content": piece}, "finish_reason": None}])
            time.sleep(0.05)
        event([{"index": 0, "delta": {}, "finish_reason": "stop"}])
        event([], usage=USAGE)
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=9100)
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    sys.stderr.write(f"stub-model: listening on {args.host}:{args.port}\n")
    server.serve_forever()


if __name__ == "__main__":
    main()
