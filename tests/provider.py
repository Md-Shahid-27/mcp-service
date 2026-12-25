"""Local Chat Completions fixture. No production credentials or network calls."""

import json
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread


def reply(history):
    if len(history) == 2:
        name, args = "read_error_count", dict(item="checkout")
    elif len(history) == 4:
        name, args = "run_python", dict(code="print(3)")
    else:
        return dict(role="assistant", content=history[-1]["content"])
    call = dict(
        id=str(len(history)), type="function", function=dict(name=name, arguments=json.dumps(args))
    )
    return dict(role="assistant", tool_calls=[call])


@contextmanager
def provider():
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            if (
                self.path != "/v1/chat/completions"
                or self.headers.get("Authorization") != "Bearer fixture-only"
            ):
                self.send_error(403)
                return
            req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append(req)
            message = reply(req["messages"])
            body = json.dumps(
                dict(
                    id="local",
                    object="chat.completion",
                    created=1,
                    model=req["model"],
                    choices=[
                        dict(
                            index=0,
                            message=message,
                            finish_reason="tool_calls" if "tool_calls" in message else "stop",
                        )
                    ],
                )
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.03}, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", requests
        finally:
            server.shutdown()
            thread.join()
