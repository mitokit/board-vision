"""A stand-in Pi clock for the tests: presses at set times, a flag at a set time, and it keeps /api/round calls."""
import os
import http.server, json, threading, time


class FakePi:
    def __init__(self, press_at, flag_at=None, loser="W"):
        self.press_at, self.flag_at, self.loser = list(press_at), flag_at, loser
        self.t0 = time.monotonic()
        self.rounds, self.pauses, self.resets = [], 0, 0
        self.names = ("", "")
        self.reset_t = None
        pi = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def do_GET(self):
                t = time.monotonic() - pi.t0
                since = 0 if pi.reset_t is None else pi.reset_t
                done = sum(1 for x in pi.press_at if since <= x <= t)
                flagged = pi.flag_at is not None and t >= pi.flag_at and pi.reset_t is None
                st = {"count": 1, "boards": [{"name": "Dark Star", "color": "#c62828",
                      "state": "flagged" if flagged else "running", "loser": pi.loser if flagged else None,
                      "active": "W" if done % 2 == 0 else "B", "moves_w": (done + 1) // 2, "moves_b": done // 2,
                      "resets": pi.resets, "white": "4:00", "black": "4:30",
                      "white_player": pi.names[0], "black_player": pi.names[1]}]}
                body = json.dumps(st).encode()
                self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                if self.path == "/api/round":
                    pi.rounds.append(body)
                    b = body["boards"][0]
                    pi.names = (b["white"], b["black"])
                    if pi.rounds[1:]:                 # the first game uses the board as it is
                        pi.resets += 1
                        pi.reset_t = time.monotonic() - pi.t0
                if self.path == "/api/pause":
                    pi.pauses += 1
                self.send_response(200); self.end_headers(); self.wfile.write(b"{}")

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_port}"

    def close(self):
        self.srv.shutdown()
