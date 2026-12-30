"""The Mac's tournament hub: a small web server for the projector page and the referee page.

  http://localhost:8090/          projector: every live board in the chess trainer's style, pieces moving,
                                  the moves in notation beside each board, the league table and who's next
  http://localhost:8090/referee   referee: moves to confirm (six photos and quick buttons), results,
                                  the players and the tournament controls. Also works from a phone or iPad
                                  on the same network, at the Mac's address.

Why a web page: the projector view wants the trainer's look (board colours, piece pictures, fonts), which a
browser draws far better than the OpenCV window, and the referee needs text boxes and buttons. The recorder's
main loop owns all the state; it hands this server a fresh snapshot several times a second and picks up the
referee's commands from a queue, so the two never change the same thing at once.
"""
from __future__ import annotations

import json
import os
import queue
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")


class Hub:
    def __init__(self, port: int = 8090, host: str = "0.0.0.0"):
        self.port, self.host = port, host
        self.state: dict = {"boards": [], "referee": [], "tournament": None}
        self.photos: dict[str, list[bytes]] = {}     # referee item id -> JPEG photos
        self.cmds: queue.Queue = queue.Queue()
        self.server = None

    def start(self) -> None:
        hub = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, body, ctype="application/json"):
                data = body if isinstance(body, bytes) else body.encode()
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                path = self.path.split("?")[0]
                if path in ("/", "/projector"):
                    return self._file("projector.html", "text/html; charset=utf-8")
                if path == "/referee":
                    return self._file("referee.html", "text/html; charset=utf-8")
                if path == "/pieces.json":
                    return self._file("pieces.json", "application/json")
                if path == "/api/hub":
                    return self._send(200, json.dumps(hub.state))
                if path.startswith("/photo/"):
                    try:
                        _, _, item, k = path.split("/")
                        return self._send(200, hub.photos[item][int(k.split(".")[0])], "image/jpeg")
                    except (KeyError, ValueError, IndexError):
                        return self._send(404, '{"error": "no such photo"}')
                self._send(404, '{"error": "not found"}')

            def _file(self, name, ctype):
                try:
                    with open(os.path.join(WEB, name), "rb") as f:
                        self._send(200, f.read(), ctype)
                except OSError:
                    self._send(404, json.dumps({"error": f"{name} is missing from boardvision/web"}))

            def do_POST(self):
                if self.path != "/api/cmd":
                    return self._send(404, '{"error": "not found"}')
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                    body = json.loads(self.rfile.read(n) or b"{}")
                    if not isinstance(body, dict) or "action" not in body:
                        raise ValueError("needs an action")
                except (ValueError, json.JSONDecodeError) as e:
                    return self._send(400, json.dumps({"error": str(e)}))
                reply: queue.Queue = queue.Queue()
                hub.cmds.put((body, reply))
                try:
                    ok, msg = reply.get(timeout=5)     # the main loop answers within a frame or two
                except queue.Empty:
                    ok, msg = False, "the recorder is busy; try again"
                self._send(200 if ok else 400, json.dumps({"ok": ok, "message": msg}))

        self.server = ThreadingHTTPServer((self.host, self.port), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self) -> None:
        if self.server:
            self.server.shutdown()
