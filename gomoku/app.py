"""Application controller wiring the UI, game state and AI search together."""

from __future__ import annotations

import contextlib
import cProfile
import datetime
import pathlib
from collections.abc import Iterator
from concurrent import futures
from functools import partial
from typing import Literal, final

from . import ui
from .board import Board, Color
from .model import SIZE, ModelEngine, PolicyModel
from .score import winner
from .search import DEFAULT_SEARCH_DEPTH, MMSearch

PROFILE_DIR = pathlib.Path("/tmp/gomoku")

type EngineKind = Literal["auto"] | ui.EngineChoice


def build_engine(
    size: int,
    kind: EngineKind = "auto",
    model_path: pathlib.Path | None = None,
    *,
    search_depth: int = DEFAULT_SEARCH_DEPTH,
) -> ModelEngine | MMSearch:
    if model_path is not None and kind == "search":
        raise ValueError("A model path cannot be used with the search engine.")
    if size == SIZE and kind != "search":
        return ModelEngine(PolicyModel.load(model_path))
    if kind == "model" or model_path is not None:
        raise ValueError(f"The model is only available for {SIZE}x{SIZE} boards.")
    return MMSearch("w", max_depth=search_depth)


@final
class App:
    """Coordinates user events, the immutable board state and AI thinking."""

    def __init__(
        self,
        canvassize: int = 600,
        profile: bool = False,
        *,
        engine: EngineKind = "auto",
        model_path: pathlib.Path | None = None,
    ) -> None:
        self.profile = profile
        self.model_path = model_path
        self.search_depth = DEFAULT_SEARCH_DEPTH
        self.engine = build_engine(SIZE, engine, model_path)
        self.ui = ui.GUI(canvassize, self.on_event)
        self.thinking: futures.Future[tuple[Board, datetime.timedelta]] | None = None
        self.thinking_executor = futures.ThreadPoolExecutor(max_workers=1)
        self._start_game()

    def run(self) -> None:
        try:
            self.ui.mainloop()
        finally:
            self.thinking_executor.shutdown(wait=False, cancel_futures=True)

    @property
    def _engine_choice(self) -> ui.EngineChoice:
        return "model" if isinstance(self.engine, ModelEngine) else "search"

    def _refresh_controls(self) -> None:
        busy = self.thinking is not None
        if busy:
            status = "AI 思考中…"
        elif self.game_ended:
            status = "对局结束"
        else:
            status = "轮到你（黑棋）"
        self.ui.update_controls(
            status,
            self._engine_choice,
            search_depth=self.search_depth,
            busy=busy,
            can_undo=not busy and bool(self.current.pieces),
        )

    def _start_game(self) -> None:
        """Draw an empty board and wait for the player's opening move."""
        self.current = Board(size=(SIZE, SIZE))
        self.game_ended = False
        self.ui.init_board(self.current)
        label = ui.ENGINE_LABELS[self._engine_choice]
        self.ui.log_message(f"新一局：玩家执黑先手，AI 执白（{label}）。")
        self._refresh_controls()

    def _undo_move(self) -> None:
        if not self.current.pieces:
            return
        count = 1 if self.current.last_piece.color == "b" else 2
        pieces = self.current.pieces[:-count]
        self.current = Board(self.current.size, pieces, step=len(pieces))
        self.game_ended = False
        self.ui.init_board(self.current)
        self.ui.log_message(f"悔棋：撤回 {count} 手，轮到黑棋。")
        self._refresh_controls()

    def _select_engine(self, choice: ui.EngineChoice) -> None:
        if choice == self._engine_choice:
            return
        try:
            self.engine = build_engine(
                SIZE,
                choice,
                self.model_path if choice == "model" else None,
                search_depth=self.search_depth,
            )
        except (OSError, ValueError) as exc:
            self._refresh_controls()
            self.ui.show_engine_error(str(exc))
            return
        self.ui.log_message(f"AI 引擎已切换为{ui.ENGINE_LABELS[choice]}。")
        self._refresh_controls()

    def _select_search_depth(self, depth: int) -> None:
        if not isinstance(self.engine, MMSearch) or depth not in ui.SEARCH_DEPTHS:
            return
        self.search_depth = self.engine.max_depth = depth
        self._refresh_controls()

    @contextlib.contextmanager
    def maybe_profile(self, step: int) -> Iterator[None]:
        """Profile the enclosed block when ``--profile`` was requested."""
        if not self.profile:
            yield
            return

        path = PROFILE_DIR / f"profile.{step}.prf"
        path.parent.mkdir(parents=True, exist_ok=True)
        profiler = cProfile.Profile()
        profiler.enable()
        try:
            yield
        finally:
            profiler.disable()
            profiler.dump_stats(path)
            print(f"Profile: {path}")

    def _update_game_end(self) -> Color | None:
        game_winner = winner(self.current)
        capacity = self.current.size[0] * self.current.size[1]
        self.game_ended = game_winner is not None or self.current.step >= capacity
        return game_winner

    def check_game_end(self) -> bool:
        """Show the winner dialog immediately if the game has ended."""
        game_winner = self._update_game_end()
        if not self.game_ended:
            return False
        self._refresh_controls()
        self.ui.show_winner_dialog(game_winner)
        return True

    def think(self) -> None:
        assert self.thinking is None
        self.thinking = self.thinking_executor.submit(
            self.choose_move, self.current, self.engine
        )
        self.ui.log_message("Thinking...")
        self._refresh_controls()

    def choose_move(
        self, board: Board, engine: ModelEngine | MMSearch
    ) -> tuple[Board, datetime.timedelta]:
        """Run the selected AI engine in the worker thread."""
        with self.maybe_profile(board.step):
            return engine(board)

    def on_event(self, event: ui.UIEvent) -> None:
        if isinstance(event, ui.Tick):
            self._on_tick()
            return
        if self.thinking is not None:
            return
        if isinstance(event, ui.BoardClick):
            self._on_board_click(event)
        elif isinstance(event, ui.NewGame):
            if self.game_ended or not self.current.pieces or self.ui.confirm_new_game():
                self._start_game()
        elif isinstance(event, ui.UndoMove):
            self._undo_move()
        elif isinstance(event, ui.SelectEngine):
            self._select_engine(event.engine)
        elif isinstance(event, ui.SelectSearchDepth):
            self._select_search_depth(event.depth)

    def _on_board_click(self, event: ui.BoardClick) -> None:
        if self.game_ended:
            return
        try:
            self.current = self.current.add(event.x, event.y)
        except RuntimeError as exc:
            self.ui.log_message(f"Invalid move: {exc}")
            return

        piece = self.current.last_piece
        self.ui.render_piece(piece)
        self.ui.log_message(f"You put on {piece}")

        if not self.check_game_end():
            self.think()

    def _on_tick(self) -> None:
        if self.thinking is None:
            return

        if not self.thinking.done():
            if isinstance(self.engine, MMSearch):
                count = self.engine.iter_times
                self.ui.log_message(f"Thinking ... {count} nodes", amend=True)
            return

        self.current, elapsed = self.thinking.result()
        self.thinking = None
        self.ui.log_message(f"AI moved in {elapsed.total_seconds():.3f}s", amend=True)
        piece = self.current.last_piece
        self.ui.log_message(f"AI put on {piece}")
        game_winner = self._update_game_end()
        on_complete = None
        if self.game_ended:
            on_complete = partial(self.ui.show_winner_dialog, game_winner)
        self.ui.animate_ai_move(piece, on_complete=on_complete)
        self._refresh_controls()
