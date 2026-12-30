"""Voice check: hear the move a player calls out and compare it with what the camera read.

The "call your move" challenge (PROPOSED, module switched off until David says otherwise): the player says
the move out loud ("knight f three") before pressing the clock. At the press the camera reads the board, and
the screen shows both: what was called and what the camera saw. A wrong call costs a life; three wrong calls
and that player is out of the challenge (the game carries on).

Two ways to run it, from the board-vision 3 folder:
    python3 -m boardvision.voice --model vosk-model-small-en-us-0.15
        Voice only, no camera or clock: a board on screen, you call moves and it plays what it heard.
        Use this first, to see whether the microphone and the speech model understand you.
    python3 -m boardvision.live ... --voice 1 --voice-model vosk-model-small-en-us-0.15
        The full check: board 1 is the challenge board; each press compares the call with the camera.

Why Vosk: it runs on the Mac with no internet and no account, the small English model is 40 MB (Apache 2.0),
and its small models accept a grammar: a list of the only phrases to listen for (alphacephei.com/vosk/models,
SEEN 30 Dec). We give it just the spoken forms of the legal moves in the current position, so it chooses
between 20 to 40 moves instead of guessing at any English sentence. That is what makes this workable.

Privacy: audio is never saved or sent anywhere. Only the words heard (for example "knight f three") go into
the press log. Children's voices are personal data and decision D84 still applies before any junior event.
"""
from __future__ import annotations

import argparse
import json
import queue
import sys
import threading
import time

import chess

# Spoken words. A letter can be heard as a word ("see", "bee"), so each file has a few spellings; only those
# the speech model knows are used (see words_known_by). Rook is also "castle": children often call it that.
FILE_WORDS = {"a": ["a"], "b": ["b", "bee"], "c": ["c", "see"], "d": ["d", "dee"], "e": ["e"],
              "f": ["f", "eff"], "g": ["g", "gee"], "h": ["h", "aitch"]}
RANK_WORDS = {"1": "one", "2": "two", "3": "three", "4": "four", "5": "five", "6": "six", "7": "seven", "8": "eight"}
PIECE_WORDS = {chess.KNIGHT: ["knight"], chess.BISHOP: ["bishop"], chess.ROOK: ["rook", "castle"],
               chess.QUEEN: ["queen"], chess.KING: ["king"]}
CAPTURE_WORDS = ["takes", "captures"]
LIVES = 3


def words_known_by(model):
    """A test for whether the speech model knows a word (Vosk's Model.find_word returns -1 if not)."""
    finder = getattr(model, "find_word", None)
    if finder is None:
        return lambda w: True
    return lambda w: finder(w) != -1


def spoken_forms(board: chess.Board, known=lambda w: True) -> dict[str, set[str]]:
    """Every phrase we accept for each legal move, mapped to the moves it could mean (as UCI strings).

    Why several phrasings: players say "e four", "pawn to e four" or "e two e four" for the same move, and a
    child learning coordinates may name the square the piece came from. A phrase that fits two moves (two
    knights can reach d2 and the call was just "knight d two") maps to both, and the judge treats it as right
    if the camera saw either, with a hint to say which piece.
    """
    files = {f: [w for w in ws if known(w)] or [f] for f, ws in FILE_WORDS.items()}
    pieces = {p: [w for w in ws if known(w)] or ws[:1] for p, ws in PIECE_WORDS.items()}
    caps = [w for w in CAPTURE_WORDS if known(w)] or ["takes"]
    out: dict[str, set[str]] = {}

    def sq(s: int) -> list[str]:
        name = chess.square_name(s)
        return [f"{fw} {RANK_WORDS[name[1]]}" for fw in files[name[0]]]

    def add(phrase: str, mv: chess.Move, check: bool) -> None:
        out.setdefault(phrase, set()).add(mv.uci())
        if check:
            out.setdefault(phrase + " check", set()).add(mv.uci())

    castle_k = [m for m in board.legal_moves if board.is_kingside_castling(m)]
    castle_q = [m for m in board.legal_moves if board.is_queenside_castling(m)]
    for mv in board.legal_moves:
        check = board.gives_check(mv)
        if mv in castle_k or mv in castle_q:
            side = ["short", "king side", "o o"] if mv in castle_k else ["long", "queen side", "o o o"]
            add("castles", mv, check)
            add("castle", mv, check)
            for s in side:
                add(f"castles {s}" if s not in ("o o", "o o o") else s, mv, check)
            add(f"{side[0]} castle", mv, check)
            continue
        piece = board.piece_type_at(mv.from_square)
        capture = board.is_capture(mv)
        dests, froms = sq(mv.to_square), sq(mv.from_square)
        promo = ""
        if mv.promotion:
            promo = " " + pieces[mv.promotion][0]
        if piece == chess.PAWN:
            from_file = files[chess.square_name(mv.from_square)[0]]
            for d in dests:
                if capture:
                    for c in caps:
                        for ff in from_file:
                            add(f"{ff} {c} {d}{promo}", mv, check)
                        add(f"pawn {c} {d}{promo}", mv, check)
                        for f0 in froms:
                            add(f"{f0} {c} {d}{promo}", mv, check)
                else:
                    add(f"{d}{promo}", mv, check)
                    add(f"pawn {d}{promo}", mv, check)
                    add(f"pawn to {d}{promo}", mv, check)
                    for f0 in froms:
                        add(f"{f0} {d}{promo}", mv, check)
                        add(f"{f0} to {d}{promo}", mv, check)
                if mv.promotion:
                    add(f"{d} promotes to{promo}", mv, check)
        else:
            from_name = chess.square_name(mv.from_square)
            for pw in pieces[piece]:
                for d in dests:
                    links = [f"{c} " for c in caps] if capture else ["", "to "]
                    for link in links:
                        add(f"{pw} {link}{d}", mv, check)
                        for f0 in froms:                      # the full from-square: "knight g one f three"
                            add(f"{pw} {f0} {link}{d}", mv, check)
                        for fw in files[from_name[0]]:        # the SAN tie-break: "knight b d two"
                            add(f"{pw} {fw} {link}{d}", mv, check)
                        add(f"{pw} {RANK_WORDS[from_name[1]]} {link}{d}", mv, check)
    return out


def match(text: str, forms: dict[str, set[str]]) -> tuple[str, set[str]]:
    """The moves a heard phrase means. If several phrases ran together, the last one counts."""
    words = text.lower().replace("[unk]", " ").split()
    for k in range(len(words), 0, -1):
        phrase = " ".join(words[-k:])
        if phrase in forms:
            return phrase, set(forms[phrase])
    return " ".join(words), set()


# ---------------------------------------------------------------------------------------------------------
# Judging a call against the camera
# ---------------------------------------------------------------------------------------------------------
class Challenge:
    """Lives and results for one board's 'call your move' challenge."""

    def __init__(self, lives: int = LIVES):
        self.lives = {True: lives, False: lives}     # White, Black
        self.right = {True: 0, False: 0}
        self.line = "Call your move, then press the clock"
        self.log: list[dict] = []

    def judge(self, white: bool, heard: str | None, called: set[str], camera_uci: str | None,
              camera_san: str | None) -> dict:
        """Compare one call with the camera's reading.

        A wrong call only costs a life when the camera was sure of its reading (it accepted a single move).
        When the camera flags the press, the referee decides: a camera mistake must never cost a child a life.
        Not being heard costs nothing either: the microphone may simply have missed it.
        """
        who = "White" if white else "Black"
        res = {"side": who.lower(), "heard": heard, "called": sorted(called), "camera": camera_san}
        if self.lives[white] <= 0:
            res["verdict"] = "out"
            self.line = f"{who} is already out of the challenge"
        elif camera_uci is None:
            res["verdict"] = "referee"
            self.line = f"{who} called '{heard or 'nothing heard'}': the camera isn't sure, referee decides"
        elif not heard:
            res["verdict"] = "not heard"
            self.line = f"Camera {camera_san}. Didn't hear {who}'s call: no life lost"
        elif not called:
            res["verdict"] = "not a move"
            self.line = f"Heard '{heard}', which isn't a legal move here. Camera {camera_san}: no life lost"
        elif camera_uci in called:
            res["verdict"] = "right"
            self.right[white] += 1
            extra = "  (say which piece next time)" if len(called) > 1 else ""
            self.line = f"{who} called {camera_san}, camera saw {camera_san}: RIGHT{extra}"
        else:
            res["verdict"] = "wrong"
            self.lives[white] -= 1
            self.line = (f"{who} called '{heard}', camera saw {camera_san}: WRONG, "
                         f"{self.lives[white]} {'life' if self.lives[white] == 1 else 'lives'} left")
            if self.lives[white] == 0:
                self.line += f". {who} is out of the challenge"
        res["lives"] = self.lives[white]
        self.log.append(res)
        return res

    def hearts(self) -> str:
        return (f"W {'o' * self.lives[True]}{'.' * (LIVES - self.lives[True])}   "
                f"B {'o' * self.lives[False]}{'.' * (LIVES - self.lives[False])}")


# ---------------------------------------------------------------------------------------------------------
# Listening
# ---------------------------------------------------------------------------------------------------------
class Listener(threading.Thread):
    """Listens to the microphone all the time and keeps the calls it hears, with the time heard.

    The grammar is rebuilt whenever the position changes (set_position), so the speech model only ever
    listens for the legal moves of the side to move.
    """
    daemon = True

    def __init__(self, model_path: str, device=None, rate: int = 16000):
        super().__init__()
        import vosk
        vosk.SetLogLevel(-1)
        self.vosk = vosk
        self.model = vosk.Model(model_path)
        self.known = words_known_by(self.model)
        self.device, self.rate = device, rate
        self.lock = threading.Lock()
        self.want = chess.Board()
        self.fen = None
        self.forms: dict[str, set[str]] = {}
        self.calls: list[tuple[float, str, set[str], str]] = []   # (time heard, phrase, moves, position)
        self.partial = ""
        self.error = ""
        self.audio: queue.Queue = queue.Queue()

    def set_position(self, board: chess.Board) -> None:
        with self.lock:
            self.want = board.copy(stack=False)

    def _recogniser(self):
        with self.lock:
            board = self.want.copy(stack=False)
        forms = spoken_forms(board, self.known)
        rec = self.vosk.KaldiRecognizer(self.model, self.rate, json.dumps(sorted(forms) + ["[unk]"]))
        self.forms, self.fen = forms, board.fen()
        return rec

    def run(self) -> None:
        try:
            import sounddevice as sd
        except Exception as e:
            self.error = f"sounddevice not installed ({e})"
            return
        try:
            stream = sd.RawInputStream(samplerate=self.rate, blocksize=4000, dtype="int16", channels=1,
                                       device=self.device, callback=lambda data, *_: self.audio.put(bytes(data)))
        except Exception as e:
            self.error = f"microphone didn't open ({e}): allow Terminal in Privacy & Security > Microphone"
            return
        with stream:
            rec = self._recogniser()
            while True:
                with self.lock:
                    stale = self.want.fen() != self.fen
                if stale:
                    rec = self._recogniser()
                data = self.audio.get()
                if rec.AcceptWaveform(data):
                    text = json.loads(rec.Result()).get("text", "")
                    self.partial = ""
                    if text and text != "[unk]":
                        phrase, moves = match(text, self.forms)
                        with self.lock:
                            self.calls.append((time.monotonic(), phrase, moves, self.fen))
                else:
                    self.partial = json.loads(rec.PartialResult()).get("partial", "")

    def take_call(self, since: float, fen: str, wait: float = 1.2) -> tuple[str | None, set[str]]:
        """The last call heard since `since` for this position. If the player is still mid-word, wait a moment
        for the speech model to finish it (it gives a final answer after a short silence)."""
        end = time.monotonic() + wait
        while True:
            with self.lock:
                mine = [c for c in self.calls if c[0] >= since and c[3] == fen]
            if mine or not self.partial or time.monotonic() > end:
                break
            time.sleep(0.05)
        if not mine:
            return None, set()
        return mine[-1][1], set(mine[-1][2])


# ---------------------------------------------------------------------------------------------------------
# Voice-only test: no camera, no clock
# ---------------------------------------------------------------------------------------------------------
def voice_only(model: str, device=None) -> None:
    import cv2
    import numpy as np
    from .live import mini_board, text
    lis = Listener(model, device)
    lis.start()
    board = chess.Board()
    lis.set_position(board)
    seen, last = 0, "Say a move, e.g. 'e four' or 'knight f three'"
    win = "Voice check (U undo, R restart, Q quit)"
    cv2.namedWindow(win, cv2.WINDOW_NORMAL)
    while True:
        if lis.error:
            sys.exit(lis.error)
        with lis.lock:
            new = lis.calls[seen:]
            seen = len(lis.calls)
        for t, phrase, moves, fen in new:
            if fen != board.fen():
                continue
            if len(moves) == 1:
                mv = chess.Move.from_uci(next(iter(moves)))
                last = f"Heard '{phrase}' = {board.san(mv)}"
                board.push(mv)
                lis.set_position(board)
            elif moves:
                last = f"Heard '{phrase}': could be {', '.join(board.san(chess.Move.from_uci(u)) for u in sorted(moves))}. Say which piece"
            else:
                last = f"Heard '{phrase}': not a legal move here"
            print(last)
        img = np.full((560, 900, 3), 32, np.uint8)
        mb = mini_board(board, 480)
        img[40:40 + mb.shape[0], 20:20 + mb.shape[1]] = mb
        text(img, f"{'White' if board.turn else 'Black'} to move", (520, 70), 0.8, (0, 220, 255), 2)
        for k, line in enumerate([last[i:i + 34] for i in range(0, len(last), 34)][:6]):
            text(img, line, (520, 120 + 28 * k), 0.6)
        text(img, f"hearing: {lis.partial}"[:40], (520, 330), 0.55, (150, 220, 150))
        text(img, "U undo   R restart   Q quit", (520, 520), 0.55, (180, 180, 180))
        cv2.imshow(win, img)
        k = cv2.waitKey(30) & 0xFF
        if k in (ord("q"), 27):
            break
        if k == ord("u") and board.move_stack:
            board.pop()
            lis.set_position(board)
        if k == ord("r"):
            board = chess.Board()
            lis.set_position(board)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="Voice-only test of move calling (no camera, no clock).")
    ap.add_argument("--model", default="vosk-model-small-en-us-0.15", help="the unzipped Vosk model folder")
    ap.add_argument("--mic", default=None, help="microphone number or name (see --list-mics)")
    ap.add_argument("--list-mics", action="store_true")
    ap.add_argument("--phrases", action="store_true", help="print the phrases accepted in the starting position")
    a = ap.parse_args(argv)
    if a.list_mics:
        import sounddevice as sd
        print(sd.query_devices())
        return
    if a.phrases:
        for p, m in sorted(spoken_forms(chess.Board()).items()):
            print(f"{p:32s} {', '.join(sorted(m))}")
        return
    mic = int(a.mic) if a.mic and a.mic.isdigit() else a.mic
    voice_only(a.model, mic)


if __name__ == "__main__":
    main()
