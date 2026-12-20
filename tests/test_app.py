from collections.abc import Iterator
from concurrent.futures import Future
from datetime import timedelta
from pathlib import Path
from unittest.mock import Mock, call

import pytest

from gomoku import ui
from gomoku.app import App, EngineKind
from gomoku.board import Board, Color, Piece
from gomoku.model import ModelEngine, PolicyModel
from gomoku.search import MMSearch

EMPTY_BOARD = Board((15, 15))


@pytest.fixture
def gui(monkeypatch: pytest.MonkeyPatch) -> Mock:
    gui = Mock(spec=ui.GUI)
    monkeypatch.setattr(ui, "GUI", Mock(return_value=gui))
    return gui


@pytest.fixture
def app(gui: Mock) -> Iterator[App]:
    app = App()
    with app.thinking_executor:
        yield app


def play_turn(app: App, x: int, y: int) -> None:
    app.on_event(ui.BoardClick(x, y))
    pending = app.thinking
    assert pending is not None
    pending.result(timeout=10)
    app.on_event(ui.Tick())


def winning_board(color: Color) -> Board:
    board = EMPTY_BOARD
    if color == "b":
        for x in range(4):
            board = board.add(x, 0).add(x, 2)
        return board.add(4, 0)
    for x in range(5):
        board = board.add(2 * x, 0).add(x, 2)
    return board


@pytest.mark.parametrize(
    ("engine", "choice"), [("auto", "model"), ("search", "search")]
)
def test_player_opens_and_ai_answers(
    engine: EngineKind, choice: ui.EngineChoice, gui: Mock
) -> None:
    app = App(engine=engine)

    with app.thinking_executor:
        app.on_event(ui.Tick())
        assert app.current == EMPTY_BOARD
        assert app.thinking is None
        gui.update_controls.assert_called_with(
            "轮到你（黑棋）", choice, search_depth=5, busy=False, can_undo=False
        )
        gui.init_board.assert_called_once_with(app.current)
        gui.render_piece.assert_not_called()
        gui.animate_ai_move.assert_not_called()

        opening = Piece("b", 0, 0)
        app.on_event(ui.BoardClick(*opening.pos))
        assert app.current.pieces == (opening,)
        gui.render_piece.assert_called_once_with(opening)

        pending = app.thinking
        assert pending is not None
        pending.result(timeout=10)
        app.on_event(ui.Tick())

        first, reply = app.current.pieces
        assert first == opening
        assert reply.color == "w"
        assert reply.pos != opening.pos
        assert app.current.contains(*reply.pos)
        assert app.current.next_color == "b"
        assert app.thinking is None
        gui.render_piece.assert_called_once_with(opening)
        gui.animate_ai_move.assert_called_once_with(reply, on_complete=None)
        gui.update_controls.assert_called_with(
            "轮到你（黑棋）", choice, search_depth=5, busy=False, can_undo=True
        )


def test_empty_board_controls(app: App, gui: Mock) -> None:
    app.on_event(ui.UndoMove())
    gui.init_board.assert_called_once_with(EMPTY_BOARD)

    app.on_event(ui.NewGame())
    gui.confirm_new_game.assert_not_called()
    assert gui.init_board.call_args_list == [call(EMPTY_BOARD), call(EMPTY_BOARD)]


def test_new_game_confirmation(app: App, gui: Mock) -> None:
    play_turn(app, 0, 0)
    board = app.current
    engine = app.engine
    gui.confirm_new_game.side_effect = [False, True]

    app.on_event(ui.NewGame())
    assert app.current == board
    gui.init_board.assert_called_once_with(EMPTY_BOARD)

    app.on_event(ui.NewGame())
    assert gui.confirm_new_game.call_count == 2
    assert app.current == EMPTY_BOARD
    assert app.engine is engine
    assert not app.game_ended
    gui.init_board.assert_called_with(EMPTY_BOARD)
    gui.update_controls.assert_called_with(
        "轮到你（黑棋）", "model", search_depth=5, busy=False, can_undo=False
    )


def test_restarts_after_terminal_without_confirmation(app: App, gui: Mock) -> None:
    app.current = winning_board("w")
    assert app.check_game_end()

    app.on_event(ui.NewGame())
    gui.confirm_new_game.assert_not_called()
    assert app.current == EMPTY_BOARD
    assert not app.game_ended
    gui.init_board.assert_called_with(EMPTY_BOARD)


def test_undo_restores_previous_player_turn(app: App, gui: Mock) -> None:
    play_turn(app, 0, 0)
    app.on_event(ui.UndoMove())
    assert app.current == EMPTY_BOARD
    gui.init_board.assert_called_with(EMPTY_BOARD)
    gui.update_controls.assert_called_with(
        "轮到你（黑棋）", "model", search_depth=5, busy=False, can_undo=False
    )


@pytest.mark.parametrize(("color", "count"), [("b", 1), ("w", 2)])
def test_undo_reopens_terminal_board(
    app: App, gui: Mock, color: Color, count: int
) -> None:
    terminal = winning_board(color)
    app.current = terminal

    def check_dialog(winner: Color) -> None:
        assert winner == color
        gui.update_controls.assert_called_with(
            "对局结束", "model", search_depth=5, busy=False, can_undo=True
        )

    gui.show_winner_dialog.side_effect = check_dialog
    assert app.check_game_end()
    gui.show_winner_dialog.assert_called_once_with(color)

    app.on_event(ui.UndoMove())
    assert not app.game_ended
    assert app.current == Board(
        terminal.size, terminal.pieces[:-count], step=terminal.step - count
    )
    assert app.current.next_color == "b"
    gui.init_board.assert_called_with(app.current)
    gui.show_winner_dialog.side_effect = None
    play_turn(app, 14, 14)
    assert app.current.step == terminal.step - count + 2


def test_controls_stay_locked_until_ui_applies_ai_move(
    app: App, gui: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    app.on_event(ui.SelectEngine("search"))
    pending: Future[tuple[Board, timedelta]] = Future()
    monkeypatch.setattr(app.thinking_executor, "submit", Mock(return_value=pending))
    app.on_event(ui.BoardClick(0, 0))
    opening = app.current
    engine = app.engine
    assert isinstance(engine, MMSearch)
    gui.update_controls.assert_called_with(
        "AI 思考中…", "search", search_depth=5, busy=True, can_undo=False
    )

    for finished in (False, True):
        if finished:
            pending.set_result((opening.add(1, 0), timedelta()))
        app.on_event(ui.NewGame())
        app.on_event(ui.UndoMove())
        app.on_event(ui.SelectEngine("model"))
        app.on_event(ui.SelectSearchDepth(2))
        app.on_event(ui.BoardClick(0, 1))
        assert app.current == opening
        assert app.engine is engine
        assert engine.max_depth == 5
        gui.confirm_new_game.assert_not_called()
        gui.init_board.assert_called_once_with(EMPTY_BOARD)
        gui.update_controls.assert_called_with(
            "AI 思考中…", "search", search_depth=5, busy=True, can_undo=False
        )

    app.on_event(ui.Tick())
    reply = opening.add(1, 0)
    assert app.current == reply
    gui.update_controls.assert_called_with(
        "轮到你（黑棋）", "search", search_depth=5, busy=False, can_undo=True
    )

    # The player can move without waiting for the AI animation to complete.
    app.on_event(ui.BoardClick(0, 1))
    assert app.current == reply.add(0, 1)
    gui.render_piece.assert_called_with(app.current.last_piece)


def test_ai_win_locks_board_before_animation_announces_winner(
    app: App, gui: Mock
) -> None:
    terminal = winning_board("w")
    app.current = Board(terminal.size, terminal.pieces[:-1], step=terminal.step - 1)
    pending: Future[tuple[Board, timedelta]] = Future()
    pending.set_result((terminal, timedelta()))
    app.thinking = pending

    app.on_event(ui.Tick())

    assert app.game_ended
    assert app.current == terminal
    assert gui.animate_ai_move.call_args.args == (terminal.last_piece,)
    gui.show_winner_dialog.assert_not_called()
    gui.update_controls.assert_called_with(
        "对局结束", "model", search_depth=5, busy=False, can_undo=True
    )
    app.on_event(ui.BoardClick(14, 14))
    assert app.current == terminal
    gui.render_piece.assert_not_called()

    gui.animate_ai_move.call_args.kwargs["on_complete"]()
    gui.show_winner_dialog.assert_called_once_with("w")


def test_player_win_is_announced_immediately(app: App, gui: Mock) -> None:
    terminal = winning_board("b")
    app.current = Board(terminal.size, terminal.pieces[:-1], step=terminal.step - 1)

    app.on_event(ui.BoardClick(*terminal.last_piece.pos))

    assert app.game_ended
    assert app.thinking is None
    gui.render_piece.assert_called_once_with(terminal.last_piece)
    gui.animate_ai_move.assert_not_called()
    gui.show_winner_dialog.assert_called_once_with("b")


def test_search_settings_preserve_board_and_apply_on_next_turn(
    app: App, gui: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    play_turn(app, 0, 0)
    board = app.current
    app.on_event(ui.SelectEngine("search"))
    app.on_event(ui.SelectSearchDepth(2))
    assert app.current == board
    assert isinstance(app.engine, MMSearch)
    assert app.engine.max_depth == 2
    gui.init_board.assert_called_once_with(EMPTY_BOARD)
    gui.update_controls.assert_called_with(
        "轮到你（黑棋）", "search", search_depth=2, busy=False, can_undo=True
    )

    choose_move = Mock(wraps=app.choose_move)
    monkeypatch.setattr(app, "choose_move", choose_move)
    x = next(x for x in (13, 14) if all(p.pos != (x, 14) for p in board.pieces))
    play_turn(app, x, 14)
    choose_move.assert_called_once_with(board.add(x, 14), app.engine)


def test_search_depth_survives_engine_switch_and_restart(app: App, gui: Mock) -> None:
    app.on_event(ui.SelectEngine("search"))
    app.on_event(ui.SelectSearchDepth(2))
    app.on_event(ui.SelectEngine("model"))
    app.on_event(ui.SelectSearchDepth(3))  # The model cannot change search settings.
    app.on_event(ui.SelectEngine("search"))
    app.on_event(ui.SelectSearchDepth(0))  # Outside the range offered by the panel.
    app.on_event(ui.NewGame())

    assert isinstance(app.engine, MMSearch)
    assert app.engine.max_depth == 2
    gui.update_controls.assert_called_with(
        "轮到你（黑棋）", "search", search_depth=2, busy=False, can_undo=False
    )


def test_switch_back_to_custom_model(
    gui: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    load = Mock(return_value=PolicyModel.load())
    monkeypatch.setattr(PolicyModel, "load", load)
    weights = Path("custom.npz")
    app = App(model_path=weights)
    with app.thinking_executor:
        app.on_event(ui.SelectEngine("search"))
        assert isinstance(app.engine, MMSearch)
        app.on_event(ui.SelectEngine("model"))
        assert isinstance(app.engine, ModelEngine)
        assert load.call_args_list == [call(weights), call(weights)]
        gui.update_controls.assert_called_with(
            "轮到你（黑棋）", "model", search_depth=5, busy=False, can_undo=False
        )


def test_switch_failure_restores_previous_selection(
    app: App, gui: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    play_turn(app, 0, 0)
    app.on_event(ui.SelectEngine("search"))
    engine = app.engine
    board = app.current
    monkeypatch.setattr(
        PolicyModel, "load", Mock(side_effect=ValueError("bad weights"))
    )

    app.on_event(ui.SelectEngine("model"))
    assert app.current == board
    assert app.engine is engine
    gui.update_controls.assert_called_with(
        "轮到你（黑棋）", "search", search_depth=5, busy=False, can_undo=True
    )
    gui.show_engine_error.assert_called_once_with("bad weights")
