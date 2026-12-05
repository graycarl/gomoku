from unittest.mock import Mock

import pytest

from gomoku import ui
from gomoku.app import App
from gomoku.board import Board, Piece


@pytest.mark.parametrize("size", [15, 7], ids=["model", "search"])
def test_player_opens_and_ai_answers(
    size: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    gui = Mock(spec=ui.GUI)
    monkeypatch.setattr(ui, "GUI", Mock(return_value=gui))
    app = App(boardsize=size)

    with app.thinking_executor:
        app.on_event(ui.Tick())
        assert app.current == Board((size, size))
        assert app.thinking is None
        gui.init_board.assert_called_once_with(app.current)
        gui.render_piece.assert_not_called()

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
        assert gui.render_piece.call_count == 2
        gui.render_piece.assert_called_with(reply)
