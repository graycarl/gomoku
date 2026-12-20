"""Headless rules, persistence, and AI turns for the browser worker."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Literal, TypedDict, cast

from .board import Board, Color
from .model import CELLS, SIZE, ModelEngine, PolicyModel
from .score import winner
from .search import DEFAULT_SEARCH_DEPTH, MMSearch

type Engine = Literal["model", "search"]
type Phase = Literal["player", "ai", "ended"]


class GameSave(TypedDict):
    version: Literal[1]
    moves: list[list[int]]
    engine: Engine
    depth: int


class GameSnapshot(TypedDict):
    save: GameSave
    phase: Phase
    winner: Color | None
    canUndo: bool


def _engine_name(name: object) -> Engine:
    if type(name) is str:
        if name == "model":
            return "model"
        if name == "search":
            return "search"
    raise ValueError("Engine must be 'model' or 'search'.")


def _search_depth(depth: object) -> int:
    if type(depth) is not int or not 1 <= depth <= 5:
        raise ValueError("Search depth must be an integer from 1 to 5.")
    return depth


def _place(board: Board, x: object, y: object) -> Board:
    if type(x) is not int or type(y) is not int or not board.contains(x, y):
        raise ValueError("Move must specify integer coordinates inside the board.")
    try:
        return board.add(x, y)
    except RuntimeError as exc:
        raise ValueError(str(exc)) from exc


class WebGame:
    """Own one local game; the worker schedules the synchronous white reply."""

    def __init__(self) -> None:
        self._board = Board((SIZE, SIZE))
        self._winner: Color | None = None
        self._engine: Engine = "model"
        self._depth = DEFAULT_SEARCH_DEPTH
        self._model: ModelEngine | None = None
        self._replying = False

    @property
    def _phase(self) -> Phase:
        if self._winner is not None or self._board.step == CELLS:
            return "ended"
        return "player" if self._board.next_color == "b" else "ai"

    def _require_idle(self) -> None:
        if self._phase == "ai":
            raise ValueError("An AI reply is pending.")

    def _set_board(self, board: Board) -> None:
        self._winner = winner(board)
        self._board = board

    def _get_model(self) -> ModelEngine:
        if self._model is None:
            self._model = ModelEngine(PolicyModel.load())
        return self._model

    def snapshot(self) -> GameSnapshot:
        phase = self._phase
        return {
            "save": {
                "version": 1,
                "moves": [[piece.x, piece.y] for piece in self._board.pieces],
                "engine": self._engine,
                "depth": self._depth,
            },
            "phase": phase,
            "winner": self._winner,
            "canUndo": phase != "ai" and bool(self._board.pieces),
        }

    def restore(self, save: object) -> None:
        """Replay a version 1 save, committing nothing until it is valid."""
        self._require_idle()
        if not isinstance(save, dict):
            raise ValueError("Save must be an object.")
        data = cast("dict[object, object]", save)
        if data.keys() != {"version", "moves", "engine", "depth"}:
            raise ValueError("Save fields are missing or unrecognized.")
        version = data["version"]
        if type(version) is not int or version != 1:
            raise ValueError("Unsupported save version.")
        engine = _engine_name(data["engine"])
        depth = _search_depth(data["depth"])
        raw_moves = data["moves"]
        if not isinstance(raw_moves, list) or len(raw_moves) > CELLS:
            raise ValueError("Invalid move list in save.")

        board = Board((SIZE, SIZE))
        game_winner = None
        for move in cast("list[object]", raw_moves):
            if game_winner is not None:
                raise ValueError("Save contains moves after the game ended.")
            if not isinstance(move, list) or len(move) != 2:
                raise ValueError("Each saved move must be a pair of coordinates.")
            x, y = cast("list[object]", move)
            board = _place(board, x, y)
            game_winner = winner(board)

        self._board, self._winner = board, game_winner
        self._engine, self._depth = engine, depth

    def play(self, x: object, y: object) -> None:
        if self._phase != "player":
            raise ValueError("It is not the player's turn.")
        self._set_board(_place(self._board, x, y))

    def undo(self) -> int:
        self._require_idle()
        if not self._board.pieces:
            return 0
        count = 1 if self._board.last_piece.color == "b" else 2
        pieces = self._board.pieces[:-count]
        self._set_board(Board(self._board.size, pieces, step=len(pieces)))
        return count

    def cancel_reply(self) -> int:
        """Withdraw the unanswered black move after an AI failure."""
        if self._phase != "ai" or self._replying:
            raise ValueError("No unanswered move can be withdrawn.")
        pieces = self._board.pieces[:-1]
        self._set_board(Board(self._board.size, pieces, step=len(pieces)))
        return 1

    def reset(self) -> None:
        self._require_idle()
        self._set_board(Board((SIZE, SIZE)))

    def select_engine(self, name: object) -> None:
        self._require_idle()
        engine = _engine_name(name)
        if engine != self._engine and engine == "model":
            self._get_model()
        self._engine = engine

    def select_depth(self, depth: object) -> None:
        self._require_idle()
        if self._engine != "search":
            raise ValueError("Only the search engine has a depth setting.")
        self._depth = _search_depth(depth)

    def reply(self, progress: Callable[[int], None] | None = None) -> float:
        """Play one pending white move and return its elapsed seconds."""
        if self._phase != "ai" or self._replying:
            raise ValueError("No AI reply is available to start.")
        self._replying = True
        try:
            start = time.perf_counter()
            if self._engine == "model":
                board, _ = self._get_model()(self._board)
            else:
                _, board = MMSearch("w", max_depth=self._depth).best_next(
                    self._board, progress=progress
                )
            if board.step != self._board.step + 1:
                raise RuntimeError("The engine did not make a move.")
            self._set_board(board)
            return time.perf_counter() - start
        finally:
            self._replying = False
