"""Duelle am Brett: 4 gewinnt und Tic-Tac-Toe (zwei Spieler, die anderen schauen am Bildschirm zu).

Gemeinsamer Ablauf (DuelGame): Zug -> ... -> Runde vorbei (automatisch weiter nach ROUND_PAUSE_SECONDS oder
"Weiter") -> ... -> Endstand. Wer anfaengt, wechselt jede Runde. Wer zu lange braucht (TURN_SECONDS), bekommt
einen Zufallszug - so bleibt das Spiel nicht haengen, wenn ein Handy weg ist.

Punkte: Rundensieg 500, Unentschieden je 200, Sieger des Duells +500.
"""
from __future__ import annotations

import random

from .engine import Game
from .rooms import Room

TURN_SECONDS = 30
ROUND_PAUSE_SECONDS = 6
ROUND_POINTS, DRAW_POINTS, MATCH_BONUS = 500, 200, 500
MODES = {1: "1 Runde", 3: "Best of 3"}
MAX_ROUNDS = {1: 1, 3: 5}          # Best of 3: wer zuerst 2 gewinnt, hoechstens 5 Runden (Unentschieden)
DIRECTIONS = ((0, 1), (1, 0), (1, 1), (1, -1))


class DuelGame(Game):
    rows = cols = 3
    line = 3
    min_players = 2

    def __init__(self, room: Room, options: dict | None = None, now: float = 0.0, rng: random.Random | None = None):
        super().__init__(room, options)
        self.rng = rng or random.Random()
        opts = options or {}
        wanted = [pid for pid in (opts.get("players") or []) if pid in room.players]
        if len(set(wanted)) != 2:
            pool = [p.id for p in room.players.values() if p.connected] or list(room.players)
            wanted = self.rng.sample(pool, 2)
        self.duelists = list(dict.fromkeys(wanted))[:2]
        rounds = int(opts.get("rounds", 1)) if str(opts.get("rounds", "")).isdigit() else 1
        self.mode = rounds if rounds in MODES else 1
        self.wins = [0, 0]
        self.round = 0
        self.starter = self.rng.randrange(2)
        self.total: dict[str, int] = {}
        self.history: list[dict] = []
        self._new_round(now)

    # --- Regeln je Spiel ---------------------------------------------------------------------
    def legal_moves(self) -> list[int]:
        raise NotImplementedError

    def place(self, move: int) -> tuple[int, int]:
        """Zug ausfuehren, liefert (Zeile, Spalte) des gesetzten Steins."""
        raise NotImplementedError

    # --- Ablauf -------------------------------------------------------------------------------
    def _new_round(self, now: float) -> None:
        self.round += 1
        self.board = [[0] * self.cols for _ in range(self.rows)]
        self.turn = (self.starter + self.round - 1) % 2       # Index in duelists
        self.phase = "play"
        self.last = None
        self.win_line: list[tuple[int, int]] = []
        self.round_winner: int | None = None
        self.auto_move = False
        self.deadline = now + TURN_SECONDS
        self.pause_until = 0.0

    def _winning_line(self, r: int, c: int) -> list[tuple[int, int]]:
        who = self.board[r][c]
        for dr, dc in DIRECTIONS:
            cells = [(r, c)]
            for sign in (1, -1):
                rr, cc = r + dr * sign, c + dc * sign
                while 0 <= rr < self.rows and 0 <= cc < self.cols and self.board[rr][cc] == who:
                    cells.append((rr, cc))
                    rr, cc = rr + dr * sign, cc + dc * sign
            if len(cells) >= self.line:
                return sorted(cells)
        return []

    def _move(self, move: int, now: float, auto: bool = False) -> bool:
        if self.phase != "play" or move not in self.legal_moves():
            return False
        r, c = self.place(move)
        self.board[r][c] = self.turn + 1
        self.last = (r, c)
        self.auto_move = auto
        line = self._winning_line(r, c)
        if line:
            self.win_line = line
            self._end_round(self.turn, now)
        elif not self.legal_moves():
            self._end_round(None, now)
        else:
            self.turn = 1 - self.turn
            self.deadline = now + TURN_SECONDS
        return True

    def _add(self, pid: str, pts: int) -> None:
        self.total[pid] = self.total.get(pid, 0) + pts

    def _end_round(self, winner: int | None, now: float) -> None:
        self.round_winner = winner
        if winner is None:
            for pid in self.duelists:
                self._add(pid, DRAW_POINTS)
        else:
            self.wins[winner] += 1
            self._add(self.duelists[winner], ROUND_POINTS)
        self.history.append({"round": self.round, "winner": None if winner is None else self.duelists[winner]})
        need = 1 if self.mode == 1 else 2
        if max(self.wins) >= need or self.round >= MAX_ROUNDS[self.mode]:
            if self.wins[0] != self.wins[1]:
                self._add(self.duelists[0 if self.wins[0] > self.wins[1] else 1], MATCH_BONUS)
            self.phase = "final"
            self.finished = True
            return
        self.phase = "round_over"
        self.pause_until = now + ROUND_PAUSE_SECONDS

    def tick(self, now: float) -> bool:
        if self.phase == "play" and now >= self.deadline:
            return self._move(self.rng.choice(self.legal_moves()), now, auto=True)
        if self.phase == "round_over" and now >= self.pause_until:
            self._new_round(now)
            return True
        return False

    def on_host(self, msg: dict, now: float) -> bool:
        if msg.get("cmd") == "next" and self.phase == "round_over":
            self._new_round(now)
            return True
        return False

    def on_player(self, player_id: str, msg: dict, now: float) -> bool:
        if self.phase != "play" or player_id != self.duelists[self.turn]:
            return False
        move = msg.get("move")
        if not isinstance(move, int) or isinstance(move, bool):
            return False
        return self._move(move, now)

    # --- Ansichten ----------------------------------------------------------------------------
    def _players(self) -> list[dict]:
        out = []
        for i, pid in enumerate(self.duelists):
            p = self.room.players.get(pid)
            out.append({"id": pid, "name": p.name if p else "?", "connected": bool(p and p.connected),
                        "wins": self.wins[i], "points": self.total.get(pid, 0)})
        return out

    def _view(self, now: float) -> dict:
        winner = None
        if self.phase == "final" and self.wins[0] != self.wins[1]:
            winner = self.duelists[0 if self.wins[0] > self.wins[1] else 1]
        return {
            "phase": self.phase, "rows": self.rows, "cols": self.cols, "board": self.board,
            "players": self._players(), "turn": self.duelists[self.turn] if self.phase == "play" else None,
            "round": self.round, "mode": self.mode, "mode_label": MODES[self.mode],
            "remaining_ms": max(0, int((self.deadline - now) * 1000)) if self.phase == "play" else 0,
            "duration_ms": TURN_SECONDS * 1000,
            "pause_ms": max(0, int((self.pause_until - now) * 1000)) if self.phase == "round_over" else 0,
            "last": list(self.last) if self.last else None, "auto_move": self.auto_move,
            "win_line": [list(x) for x in self.win_line],
            "round_winner": None if self.round_winner is None else self.duelists[self.round_winner],
            "match_winner": winner,
            "legal": self.legal_moves() if self.phase == "play" else [],
        }

    def host_view(self, now: float) -> dict:
        return self._view(now)

    def player_view(self, player_id: str, now: float) -> dict:
        v = self._view(now)
        seat = self.duelists.index(player_id) if player_id in self.duelists else None
        v["seat"] = seat
        v["your_turn"] = seat is not None and self.phase == "play" and seat == self.turn
        if not v["your_turn"]:
            v["legal"] = []
        return v

    def points(self) -> dict[str, int]:
        return dict(self.total)


class ConnectFour(DuelGame):
    id = "connect4"
    title = "4 gewinnt"
    rows, cols, line = 6, 7, 4

    def legal_moves(self) -> list[int]:
        return [c for c in range(self.cols) if self.board[0][c] == 0]

    def place(self, move: int) -> tuple[int, int]:
        for r in range(self.rows - 1, -1, -1):
            if self.board[r][move] == 0:
                return r, move
        raise ValueError("Spalte voll")


class TicTacToe(DuelGame):
    id = "tictactoe"
    title = "Tic-Tac-Toe"
    rows, cols, line = 3, 3, 3

    def legal_moves(self) -> list[int]:
        return [i for i in range(9) if self.board[i // 3][i % 3] == 0]

    def place(self, move: int) -> tuple[int, int]:
        return move // 3, move % 3
