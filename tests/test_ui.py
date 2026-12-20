import sys
from typing import cast
from unittest.mock import Mock

import pytest

from gomoku import ui
from gomoku.board import Board, Piece


@pytest.fixture
def window(monkeypatch: pytest.MonkeyPatch) -> tuple[ui.GUI, Mock, Mock, Mock]:
    root = Mock()
    root.after.side_effect = (f"timer-{n}" for n in range(100))
    root.after_idle.return_value = "idle"
    canvas = Mock()
    canvas.create_oval.side_effect = iter(range(100))
    tk = Mock(Tk=lambda: root, Canvas=Mock(return_value=canvas))
    tk.ttk.Combobox.side_effect = [Mock(), Mock()]
    monkeypatch.setitem(sys.modules, "tkinter", tk)
    monkeypatch.setattr(ui, "configure_tcl_environment", Mock())
    clock = Mock(return_value=0.0)
    monkeypatch.setattr(ui, "monotonic", clock)
    gui = ui.GUI(600, Mock())
    gui.init_board(Board((15, 15)))
    root.after.reset_mock()
    return gui, root, canvas, clock


@pytest.mark.parametrize(
    ("engine", "busy", "state"),
    [
        ("search", False, "readonly"),
        ("search", True, "disabled"),
        ("model", False, "disabled"),
    ],
)
def test_search_depth_control_state(
    window: tuple[ui.GUI, Mock, Mock, Mock],
    engine: ui.EngineChoice,
    busy: bool,
    state: str,
) -> None:
    gui, _, _, _ = window
    selector = cast("Mock", gui.depth_selector)
    gui.update_controls("", engine, search_depth=3, busy=busy, can_undo=False)
    selector.set.assert_called_once_with("3")
    selector.configure.assert_called_once_with(state=state)


def test_search_depth_selection_emits_event(
    window: tuple[ui.GUI, Mock, Mock, Mock],
) -> None:
    gui, _, _, _ = window
    selector = cast("Mock", gui.depth_selector)
    event_name, on_selected = selector.bind.call_args.args
    assert event_name == "<<ComboboxSelected>>"

    selector.current.return_value = 1
    on_selected(Mock())
    event = cast("Mock", gui.on_event).call_args.args[0]
    assert isinstance(event, ui.SelectSearchDepth)
    assert event.depth == 2


def test_move_grows_and_keeps_its_marker_after_completion(
    window: tuple[ui.GUI, Mock, Mock, Mock],
) -> None:
    gui, root, canvas, clock = window
    done = Mock()
    gui.animate_ai_move(Piece("w", 0, 0), on_complete=done)
    stone, marker = canvas.create_oval.call_args_list
    assert marker.kwargs["tags"] == ("ai-move-marker",)
    start_width = stone.args[2] - stone.args[0]
    assert start_width == pytest.approx(gui.interval * 0.9 * 0.75)
    canvas.coords.assert_not_called()

    clock.return_value = 0.1
    root.after.call_args.args[1]()
    _, left, _, right, _ = canvas.coords.call_args.args
    assert start_width < right - left < gui.interval * 0.9
    root.after_idle.assert_not_called()

    clock.return_value = 0.21
    root.after.call_args.args[1]()
    _, left, _, right, _ = canvas.coords.call_args.args
    assert right - left == pytest.approx(gui.interval * 0.9)
    done.assert_not_called()
    root.after_idle.call_args.args[0]()
    done.assert_called_once_with()

    gui.render_piece(Piece("b", 1, 0))
    assert canvas.delete.call_count == 2  # board init and first AI move only
    root.after_cancel.assert_not_called()


def test_next_ai_move_settles_old_stone_and_replaces_marker(
    window: tuple[ui.GUI, Mock, Mock, Mock],
) -> None:
    gui, root, canvas, _ = window
    gui.animate_ai_move(Piece("w", 0, 0))
    gui.animate_ai_move(Piece("w", 1, 0))

    root.after_cancel.assert_called_once_with("timer-1")
    stone, left, _, right, _ = canvas.coords.call_args.args
    assert stone == 0
    assert right - left == pytest.approx(gui.interval * 0.9)
    assert canvas.delete.call_args.args == ("ai-move-marker",)
    left, _, right, _ = canvas.create_oval.call_args.args
    assert (left + right) / 2 == pytest.approx(gui.padding + gui.interval)


def test_redraw_cancels_pending_dialog_and_marks_latest_surviving_ai_move(
    window: tuple[ui.GUI, Mock, Mock, Mock],
) -> None:
    gui, root, canvas, clock = window
    gui.animate_ai_move(Piece("w", 3, 0), on_complete=Mock())
    clock.return_value = 1.0
    root.after.call_args.args[1]()
    restored = Board((15, 15)).add(0, 0).add(1, 0).add(2, 0)
    root.after.reset_mock()
    canvas.reset_mock()

    gui.init_board(restored)

    root.after_cancel.assert_called_once_with("idle")
    root.after.assert_not_called()
    canvas.delete.assert_called_once_with("all")
    assert canvas.create_oval.call_count == 4
    marker = canvas.create_oval.call_args
    assert marker.kwargs["tags"] == ("ai-move-marker",)
    left, _, right, _ = marker.args
    assert (left + right) / 2 == pytest.approx(gui.padding + gui.interval)

    canvas.reset_mock()
    gui.init_board(Board((15, 15)))
    canvas.delete.assert_called_once_with("all")
    canvas.create_oval.assert_not_called()


def test_destroying_root_cancels_animation(
    window: tuple[ui.GUI, Mock, Mock, Mock],
) -> None:
    gui, root, _, _ = window
    gui.animate_ai_move(Piece("w", 0, 0))
    event_name, on_destroy = root.bind.call_args.args
    assert event_name == "<Destroy>"
    on_destroy(Mock(widget=gui.canvas))
    root.after_cancel.assert_not_called()
    on_destroy(Mock(widget=root))
    root.after_cancel.assert_called_once_with("timer-1")
