"""The tournament, run on the Mac: players, rounds, results, saved to disk after every change.

Format (David, 30 Dec 2026, typed answer, read back as PROPOSED until he confirms):
  1. Everyone plays everyone, single games ("first round is just single games ... so that there's a real
     table going"). Colours alternate as fairly as the round-robin table allows.
  2. Then the top four play semi-finals as two games at once, one with each colour: 1st v 4th, 2nd v 3rd
     ("two simultaneous games between the top of the table and the bottom, playing for semi finals").
  3. The final is one game between the semi-final winners, and can be played blindfold.
  Level matches (and a drawn final) are settled by an Armageddon game: White 4 minutes, Black 3, no added time,
  a draw counts as a win for Black (the Squeeze Clock's rule). With three players the top two go straight to
  the final; with two, they play one game each way.

Why the Mac and not the phone page: the Squeeze Clock kept everything in one phone's browser, and on 29 Dec
results were lost. Here every change is written to tournament.json at once (written to a temporary file then
renamed, so a crash mid-write cannot leave half a file), with a numbered copy of every earlier state, which is
also what undo goes back to.

Plain data in, plain data out, no camera or network code, so it can be tested on its own.
"""
from __future__ import annotations

import json
import os
import time

POINTS = {"1-0": (1.0, 0.0), "0-1": (0.0, 1.0), "1/2-1/2": (0.5, 0.5)}
HOW = ["checkmate", "resigned", "time", "illegal moves", "agreed draw", "stalemate", "referee"]
DEFAULT_TIMES = {"league": [5, 3], "semi": [5, 3], "final": [5, 3], "armageddon": [4, 3]}  # minutes, increment
# (armageddon: White's minutes, Black's minutes, no increment)


def berger_rounds(n: int) -> list[list[tuple[int, int]]]:
    """Round-robin pairings for players 0..n-1 as (white, black), by the circle method.

    With an odd number one player sits out each round. Colours are then balanced as we go: in each game the
    player with fewer Whites so far gets White, and if level, the one who had Black last time. That keeps
    everyone within one game of equal colours, and stops anyone having the same colour three times running
    where it can be avoided.
    """
    ids = list(range(n)) + ([None] if n % 2 else [])
    m = len(ids)
    whites, last = [0] * n, [None] * n
    rounds = []
    for r in range(m - 1):
        pairs = []
        for k in range(m // 2):
            a, b = ids[k], ids[m - 1 - k]
            if a is None or b is None:
                continue
            key = lambda p: (whites[p], last[p] == "W", p)
            w, bl = (a, b) if key(a) <= key(b) else (b, a)
            whites[w] += 1
            last[w], last[bl] = "W", "B"
            pairs.append((w, bl))
        rounds.append(pairs)
        ids = [ids[0]] + [ids[-1]] + ids[1:-1]   # rotate everyone but the first
    return rounds


class Tournament:
    """All the state lives in self.data (one JSON-able dict); every method that changes it saves it."""

    def __init__(self, folder: str):
        self.folder = folder
        os.makedirs(os.path.join(folder, "history"), exist_ok=True)
        self.path = os.path.join(folder, "tournament.json")
        self.data = self._load() or {"name": os.path.basename(folder.rstrip("/")) or "Tournament",
                                     "players": [], "times": dict(DEFAULT_TIMES), "stage": "setup",
                                     "games": [], "rounds": 0, "champion": None, "blindfold_final": False,
                                     "version": 0}

    # ---------------- saving ----------------
    def _load(self):
        try:
            with open(self.path) as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def save(self, why: str) -> None:
        self.data["version"] += 1
        self.data["last_change"] = why
        self.data["saved_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        text = json.dumps(self.data, indent=1)
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)
        with open(os.path.join(self.folder, "history", f"{self.data['version']:05d}.json"), "w") as f:
            f.write(text)

    def undo(self) -> str:
        """Go back to the state before the last change (the copy in history/)."""
        v = self.data["version"]
        prev = os.path.join(self.folder, "history", f"{v - 1:05d}.json")
        if v <= 1 or not os.path.exists(prev):
            return "Nothing to undo"
        undone = self.data.get("last_change", "")
        with open(prev) as f:
            self.data = json.load(f)
        self.save(f"undo: {undone}")
        return f"Undone: {undone}"

    # ---------------- setup ----------------
    def set_name(self, name: str) -> None:
        """The name shown on the projector (the folder name is only the default)."""
        name = " ".join(str(name).split())[:60]
        if name and name != self.data["name"]:
            self.data["name"] = name
            self.save(f"named {name}")

    def set_players(self, names: list[str]) -> None:
        if self.data["stage"] != "setup":
            raise ValueError("players are fixed once the tournament has started")
        seen, clean = set(), []
        for nm in names:
            nm = " ".join(str(nm).split())[:24]
            if nm and nm.lower() not in seen:
                seen.add(nm.lower())
                clean.append(nm)
        self.data["players"] = clean
        self.save(f"players: {', '.join(clean)}")

    def set_times(self, times: dict, blindfold_final: bool | None = None) -> None:
        for k, v in times.items():
            if k in DEFAULT_TIMES and isinstance(v, list) and len(v) == 2 and all(0 <= x <= 600 for x in v):
                self.data["times"][k] = [float(v[0]), float(v[1])]
        if blindfold_final is not None:
            self.data["blindfold_final"] = bool(blindfold_final)
        self.save("time controls")

    def start(self) -> None:
        n = len(self.data["players"])
        if n < 2:
            raise ValueError("at least two players")
        rounds = berger_rounds(n)
        if n == 2:
            rounds = [[(0, 1)], [(1, 0)]]
        self.data.update(games=[], rounds=len(rounds), stage="league")
        self._add([self._game("league", r, w, b, f"League round {r}") for r, pairs in enumerate(rounds, 1)
                   for w, b in pairs])
        self.save("tournament started")

    def _game(self, stage, rnd, w, b, title, match=None):
        mins, inc = self.data["times"]["armageddon" if stage == "armageddon" else stage]
        if stage == "armageddon":
            wm, bm, inc = mins, inc, 0
        else:
            wm = bm = mins
        return {"id": 0, "stage": stage, "round": rnd,
                "white": w, "black": b, "title": title, "match": match,
                "white_minutes": wm, "black_minutes": bm, "increment": inc,
                "status": "waiting", "board": None, "result": None, "how": None, "moves": [], "pgn": None}

    def _add(self, games: list) -> None:
        for g in games:
            g["id"] = max([x["id"] for x in self.data["games"]], default=0) + 1
            self.data["games"].append(g)

    # ---------------- playing ----------------
    def name(self, i) -> str:
        return self.data["players"][i] if i is not None else ""

    def game(self, gid: int) -> dict:
        return next(g for g in self.data["games"] if g["id"] == gid)

    def playing(self) -> list:
        return [g for g in self.data["games"] if g["status"] == "playing"]

    def next_waiting(self) -> list:
        """Games that can start now, in order: only the earliest unfinished round or stage, and never a player
        who is already at a board (so a round's games wait for a free board, not for each other)."""
        waiting = [g for g in self.data["games"] if g["status"] == "waiting"]
        if not waiting:
            return []
        first = min((g["stage"] != "league", g["round"]) for g in waiting)
        busy = {p for g in self.playing() for p in (g["white"], g["black"])}
        out = []
        for g in waiting:
            if (g["stage"] != "league", g["round"]) != first:
                continue
            if g["match"] is None and (g["white"] in busy or g["black"] in busy):
                continue
            out.append(g)
            if g["match"] is None:
                busy |= {g["white"], g["black"]}
        return out

    def assign(self, gid: int, board: int) -> dict:
        g = self.game(gid)
        g.update(status="playing", board=board, started=time.strftime("%H:%M:%S"))
        self.save(f"game {gid} ({self.name(g['white'])} v {self.name(g['black'])}) to board {board + 1}")
        return g

    def record(self, gid: int, result: str, how: str, moves: list | None = None, pgn: str | None = None) -> None:
        if result not in POINTS:
            raise ValueError("result must be 1-0, 0-1 or 1/2-1/2")
        g = self.game(gid)
        if g["stage"] == "armageddon" and result == "1/2-1/2":
            result, how = "0-1", f"{how}; a draw counts as a win for Black in Armageddon"
        g.update(status="done", result=result, how=how, finished=time.strftime("%H:%M:%S"))
        if moves is not None:
            g["moves"] = moves
        if pgn:
            g["pgn"] = pgn
        self._advance()
        self.save(f"result game {gid}: {self.name(g['white'])} v {self.name(g['black'])} {result} ({how})")

    def edit_result(self, gid: int, result: str, how: str) -> None:
        """Correct a result already entered (a referee's mistake). Later stages are not redone automatically."""
        g = self.game(gid)
        if result not in POINTS:
            raise ValueError("result must be 1-0, 0-1 or 1/2-1/2")
        g.update(result=result, how=how)
        self.save(f"corrected game {gid}: {result} ({how})")

    # ---------------- table and stages ----------------
    def standings(self) -> list[dict]:
        n = len(self.data["players"])
        rows = [{"player": i, "name": self.name(i), "played": 0, "won": 0, "drawn": 0, "lost": 0, "points": 0.0,
                 "sb": 0.0} for i in range(n)]
        league = [g for g in self.data["games"] if g["stage"] == "league" and g["status"] == "done"]
        for g in league:
            pw, pb = POINTS[g["result"]]
            for p, pts in ((g["white"], pw), (g["black"], pb)):
                r = rows[p]
                r["played"] += 1
                r["points"] += pts
                r["won" if pts == 1 else "drawn" if pts == 0.5 else "lost"] += 1
        pts = {r["player"]: r["points"] for r in rows}
        for g in league:   # Sonneborn-Berger: beaten opponents' points, plus half of drawn opponents'
            pw, pb = POINTS[g["result"]]
            rows[g["white"]]["sb"] += pw * pts[g["black"]]
            rows[g["black"]]["sb"] += pb * pts[g["white"]]

        def h2h(a, b):
            s = 0.0
            for g in league:
                if {g["white"], g["black"]} == {a, b}:
                    s += POINTS[g["result"]][0 if g["white"] == a else 1] - 0.5
            return s
        rows.sort(key=lambda r: (-r["points"], -r["sb"], -r["won"], r["name"].lower()))
        for k in range(len(rows) - 1):   # two level on points and SB: the one who won their game goes first
            a, b = rows[k], rows[k + 1]
            if (a["points"], a["sb"]) == (b["points"], b["sb"]) and h2h(b["player"], a["player"]) > 0:
                rows[k], rows[k + 1] = b, a
        for k, r in enumerate(rows, 1):
            r["place"] = k
        return rows

    def match_score(self, match: str) -> tuple[int, float, int, float]:
        gs = [g for g in self.data["games"] if g["match"] == match and g["stage"] in ("semi", "final")]
        a, b = gs[0]["white"], gs[0]["black"]
        sa = sb = 0.0
        for g in gs:
            if g["status"] == "done":
                pw, pb = POINTS[g["result"]]
                sa += pw if g["white"] == a else pb
                sb += pb if g["white"] == a else pw
        return a, sa, b, sb

    def _advance(self) -> None:
        """When a stage is finished, set up the next one."""
        games = self.data["games"]
        open_ = [g for g in games if g["status"] != "done"]
        if open_:
            return
        stage = self.data["stage"]
        n = len(self.data["players"])
        table = self.standings()
        if stage == "league":
            top = [r["player"] for r in table]
            if n >= 4:
                self.data["stage"] = "semi"
                for label, (x, y) in (("Semi-final 1", (top[0], top[3])), ("Semi-final 2", (top[1], top[2]))):
                    self._add([self._game("semi", 1, x, y, f"{label}, game 1", label),
                               self._game("semi", 1, y, x, f"{label}, game 2", label)])
            elif n == 3:
                self.data["stage"] = "final"
                self._add([self._game("final", 1, top[0], top[1], "The Final", "Final")])
            else:
                self._finish_or_armageddon_league(top)
            return
        if stage in ("semi", "final"):
            matches = sorted({g["match"] for g in games if g["stage"] == stage})
            winners, need_arm = [], []
            for m in matches:
                a, sa, b, sb = self.match_score(m)
                arm = [g for g in games if g["stage"] == "armageddon" and g["match"] == m]
                if arm:
                    g = arm[-1]
                    winners.append(g["white"] if g["result"] == "1-0" else g["black"])
                elif sa != sb:
                    winners.append(a if sa > sb else b)
                else:
                    need_arm.append((m, a, b))
            if need_arm:
                self._add([self._game("armageddon", 1, a, b, f"{m}: Armageddon decider", m) for m, a, b in need_arm])
                return
            if stage == "semi":
                self.data["stage"] = "final"
                bl = " (blindfold)" if self.data.get("blindfold_final") else ""
                self._add([self._game("final", 1, winners[0], winners[1], f"The Final{bl}", "Final")])
            else:
                self.data["stage"] = "done"
                self.data["champion"] = winners[0]

    def _finish_or_armageddon_league(self, top):
        a, b = top[0], top[1]
        t = self.standings()
        if t[0]["points"] != t[1]["points"]:
            self.data["stage"], self.data["champion"] = "done", t[0]["player"]
        elif not any(g["stage"] == "armageddon" for g in self.data["games"]):
            self._add([self._game("armageddon", 1, a, b, "Armageddon decider", "League")])
        else:
            g = [g for g in self.data["games"] if g["stage"] == "armageddon"][-1]
            self.data["stage"], self.data["champion"] = "done", g["white"] if g["result"] == "1-0" else g["black"]

    def summary(self) -> dict:
        d = self.data
        return {"name": d["name"], "stage": d["stage"], "players": d["players"], "times": d["times"],
                "blindfold_final": d.get("blindfold_final", False),
                "champion": self.name(d["champion"]) if d.get("champion") is not None else None,
                "table": self.standings(), "version": d["version"], "last_change": d.get("last_change", ""),
                "games": [dict(g, white_name=self.name(g["white"]), black_name=self.name(g["black"]))
                          for g in d["games"]]}
