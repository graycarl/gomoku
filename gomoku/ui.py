"""Tkinter user interface for the Gomoku board."""

from __future__ import annotations

from collections.abc import Callable
from time import monotonic
from typing import TYPE_CHECKING, Literal, final

from .board import Board, Piece
from .tcl import configure_tcl_environment

if TYPE_CHECKING:
    import tkinter as tk

type EngineChoice = Literal["model", "search"]

ENGINE_LABELS: dict[EngineChoice, str] = {"model": "模型", "search": "搜索"}
SEARCH_DEPTHS = (1, 2, 3, 4, 5)

_PIECE_RADIUS = 0.45
_AI_MOVE_MARKER = "ai-move-marker"
_AI_MOVE_DURATION = 0.2
_AI_MOVE_FRAME_MS = 15
_AI_MOVE_START_SCALE = 0.75


class UIEvent:
    """Base class for events emitted by the UI."""


@final
class BoardClick(UIEvent):
    def __init__(self, x: int, y: int) -> None:
        self.x = x
        self.y = y


class Tick(UIEvent):
    """Periodic timer event used to poll the AI worker."""


class NewGame(UIEvent):
    """Request a new game."""


class UndoMove(UIEvent):
    """Request a return to the previous player turn."""


@final
class SelectEngine(UIEvent):
    def __init__(self, engine: EngineChoice) -> None:
        self.engine = engine


@final
class SelectSearchDepth(UIEvent):
    def __init__(self, depth: int) -> None:
        self.depth = depth


@final
class GUI:
    """Wraps a Tk window, board canvas, control panel and log area."""

    def __init__(self, canvassize: int, on_event: Callable[[UIEvent], None]) -> None:
        self.canvassize = canvassize
        self.on_event = on_event
        self.padding = canvassize / 10
        self.interval = 0.0
        self.x_positions: list[tuple[float, int]] = []
        self.y_positions: list[tuple[float, int]] = []
        self._cancel_animation: Callable[[bool], None] | None = None

        configure_tcl_environment()
        import tkinter as tk

        self.root = tk.Tk()
        self.root.title("五子棋")
        self.frame = tk.Frame(self.root, background="gray")
        self.frame.grid(column=0, row=0)
        self.frame.grid_rowconfigure(1, weight=1)
        self.canvas = self.__init_canvas(self.frame, canvassize)
        self.__init_controllers(self.frame)
        self.logarea = self.__init_logarea(self.frame)
        self.root.bind("<Destroy>", self.__on_destroy)
        self.__schedule_tick(15)

    def __init_canvas(self, frame: tk.Frame, canvassize: int) -> tk.Canvas:
        import tkinter as tk

        canvas = tk.Canvas(
            frame,
            width=canvassize,
            height=canvassize,
            background="#b85",
            highlightbackground="gray",
        )
        canvas.grid(column=0, row=0, rowspan=2)
        canvas.bind("<Button-1>", self.__canvas_click)
        return canvas

    def __canvas_click(self, event: tk.Event) -> None:
        x = self.__nearest(event.x, self.x_positions)
        y = self.__nearest(event.y, self.y_positions)
        if x is not None and y is not None:
            self.on_event(BoardClick(x, y))

    def __nearest(self, value: int, positions: list[tuple[float, int]]) -> int | None:
        for coordinate, index in positions:
            if abs(value - coordinate) < self.interval * 0.4:
                return index
        return None

    def __schedule_tick(self, timeout: int) -> None:
        def tick() -> None:
            self.on_event(Tick())
            self.root.after(timeout, tick)

        self.root.after(timeout, tick)

    def __init_controllers(self, frame: tk.Frame) -> None:
        from tkinter import ttk

        controls = ttk.LabelFrame(frame, text="控制面板", padding=10)
        controls.grid(column=1, row=0, padx=2, pady=4, sticky="ew")
        controls.grid_columnconfigure((0, 1), weight=1, uniform="controls")

        self.status_label = ttk.Label(controls)
        self.status_label.grid(column=0, row=0, columnspan=2, sticky="w", pady=(0, 8))
        ttk.Label(controls, text="AI 引擎").grid(column=0, row=1, sticky="w")
        self.engine_selector = ttk.Combobox(
            controls, values=tuple(ENGINE_LABELS.values()), state="readonly", width=8
        )
        self.engine_selector.grid(column=1, row=1, sticky="ew")
        self.engine_selector.bind("<<ComboboxSelected>>", self.__engine_selected)

        ttk.Label(controls, text="搜索层级").grid(column=0, row=2, sticky="w")
        self.depth_selector = ttk.Combobox(
            controls,
            values=tuple(str(depth) for depth in SEARCH_DEPTHS),
            state="disabled",
            width=8,
        )
        self.depth_selector.grid(column=1, row=2, sticky="ew", pady=(4, 0))
        self.depth_selector.bind("<<ComboboxSelected>>", self.__depth_selected)

        self.new_game_button = ttk.Button(
            controls, text="新一局", command=lambda: self.on_event(NewGame())
        )
        self.new_game_button.grid(
            column=0, row=3, sticky="ew", padx=(0, 3), pady=(8, 0)
        )
        self.undo_button = ttk.Button(
            controls, text="悔棋", command=lambda: self.on_event(UndoMove())
        )
        self.undo_button.grid(column=1, row=3, sticky="ew", padx=(3, 0), pady=(8, 0))

    def __engine_selected(self, _event: tk.Event) -> None:
        selected = self.engine_selector.get()
        for engine, label in ENGINE_LABELS.items():
            if label == selected:
                self.on_event(SelectEngine(engine))
                break

    def __depth_selected(self, _event: tk.Event) -> None:
        index = self.depth_selector.current()
        if 0 <= index < len(SEARCH_DEPTHS):
            self.on_event(SelectSearchDepth(SEARCH_DEPTHS[index]))

    def update_controls(
        self,
        status: str,
        engine: EngineChoice,
        *,
        search_depth: int,
        busy: bool,
        can_undo: bool,
    ) -> None:
        self.status_label.configure(text=status)
        self.engine_selector.set(ENGINE_LABELS[engine])
        self.engine_selector.configure(state="disabled" if busy else "readonly")
        self.depth_selector.set(str(search_depth))
        self.depth_selector.configure(
            state="readonly" if engine == "search" and not busy else "disabled"
        )
        self.new_game_button.configure(state="disabled" if busy else "normal")
        self.undo_button.configure(state="normal" if can_undo else "disabled")

    def __init_logarea(self, frame: tk.Frame) -> tk.Text:
        import tkinter as tk

        logarea = tk.Text(frame, background="gray", wrap="word", width=40)
        logarea.grid(column=1, row=1, padx=2, pady=4, sticky="nsew")
        return logarea

    def __on_destroy(self, event: tk.Event) -> None:
        if event.widget is self.root:
            self._stop_ai_animation()

    def init_board(self, board: Board) -> None:
        assert board.size[0] == board.size[1]
        self._stop_ai_animation()
        bsize = board.size[0]
        self.interval = (self.canvassize - self.padding * 2) / (bsize - 1)
        self.x_positions, self.y_positions = [], []
        self.canvas.delete("all")

        for i in range(board.size[0]):
            x = self.interval * i + self.padding
            self.canvas.create_line(
                x,
                self.padding,
                x,
                self.padding + self.interval * (board.size[1] - 1),
                fill="#222",
                width=2,
            )
            self.x_positions.append((x, i))

        for i in range(board.size[1]):
            y = self.interval * i + self.padding
            self.canvas.create_line(
                self.padding,
                y,
                self.padding + self.interval * (board.size[0] - 1),
                y,
                fill="#222",
                width=2,
            )
            self.y_positions.append((y, i))

        for piece in board.pieces:
            self.render_piece(piece)
        for piece in reversed(board.pieces):
            if piece.color == "w":
                self._mark_ai_move(piece)
                break

    def _circle_bounds(
        self, piece: Piece, radius: float
    ) -> tuple[float, float, float, float]:
        cx = self.padding + self.interval * piece.x
        cy = self.padding + self.interval * piece.y
        half = self.interval * radius
        return cx - half, cy - half, cx + half, cy + half

    def _draw_piece(self, piece: Piece, scale: float = 1.0) -> int:
        return self.canvas.create_oval(
            *self._circle_bounds(piece, _PIECE_RADIUS * scale),
            outline="gray",
            width=1,
            fill="pink" if piece.color == "w" else "#222",
        )

    def render_piece(self, piece: Piece) -> None:
        self._draw_piece(piece)

    def _mark_ai_move(self, piece: Piece) -> None:
        self.canvas.create_oval(
            *self._circle_bounds(piece, 0.09),
            outline="",
            fill="#83263a",
            tags=(_AI_MOVE_MARKER,),
        )

    def _stop_ai_animation(self, *, settle: bool = False) -> None:
        if self._cancel_animation is not None:
            self._cancel_animation(settle)
            self._cancel_animation = None

    def animate_ai_move(
        self, piece: Piece, *, on_complete: Callable[[], None] | None = None
    ) -> None:
        self._stop_ai_animation(settle=True)
        self.canvas.delete(_AI_MOVE_MARKER)
        stone = self._draw_piece(piece, _AI_MOVE_START_SCALE)
        self._mark_ai_move(piece)
        start = monotonic()
        timer: str

        def complete() -> None:
            self._cancel_animation = None
            if on_complete is not None:
                on_complete()

        def frame() -> None:
            nonlocal timer
            progress = min(1.0, (monotonic() - start) / _AI_MOVE_DURATION)
            eased = 1.0 - (1.0 - progress) ** 2
            scale = _AI_MOVE_START_SCALE + (1.0 - _AI_MOVE_START_SCALE) * eased
            bounds = self._circle_bounds(piece, _PIECE_RADIUS * scale)
            self.canvas.coords(stone, *bounds)
            if progress < 1.0:
                timer = self.root.after(_AI_MOVE_FRAME_MS, frame)
            elif on_complete is not None:
                # Let Tk repaint the final frame before opening a modal dialog.
                timer = self.root.after_idle(complete)
            else:
                complete()

        def cancel(settle: bool) -> None:
            self.root.after_cancel(timer)
            if settle:
                self.canvas.coords(stone, *self._circle_bounds(piece, _PIECE_RADIUS))

        timer = self.root.after(_AI_MOVE_FRAME_MS, frame)
        self._cancel_animation = cancel

    def log_message(self, message: str, *, amend: bool = False) -> None:
        if amend:
            start = self.logarea.index("end-2l linestart")
            self.logarea.delete(start, "end-1c")
        self.logarea.insert("end", message + "\n")
        self.logarea.see("end")

    def confirm_new_game(self) -> bool:
        from tkinter import messagebox

        return messagebox.askyesno(
            "新一局", "当前对局尚未结束。请确认是否开始新一局。", parent=self.root
        )

    def show_engine_error(self, detail: str) -> None:
        from tkinter import messagebox

        messagebox.showerror("无法切换 AI 引擎", detail, parent=self.root)

    def show_winner_dialog(self, winner_color: str | None) -> None:
        from tkinter import messagebox

        if winner_color is None:
            messagebox.showinfo("游戏结束", "游戏结束！平局。", parent=self.root)
        else:
            winner_name = "黑棋" if winner_color == "b" else "白棋"
            messagebox.showinfo(
                "游戏结束", f"游戏结束！{winner_name}获胜！", parent=self.root
            )

    def mainloop(self) -> None:
        self.root.mainloop()
