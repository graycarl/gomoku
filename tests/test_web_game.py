from collections.abc import Sequence
from itertools import pairwise

import pytest

from gomoku.board import Board, Position
from gomoku.model import SIZE, ModelEngine, PolicyModel
from gomoku.search import DEFAULT_SEARCH_DEPTH, MMSearch
from gomoku.web_game import Engine, GameSave, WebGame


def _save(
    moves: Sequence[Position] = (), *, engine: Engine = "search", depth: int = 2
) -> GameSave:
    return {
        "version": 1,
        "moves": [[x, y] for x, y in moves],
        "engine": engine,
        "depth": depth,
    }


def test_empty_game_and_edge_move() -> None:
    game = WebGame()
    initial = {
        "save": _save(engine="model", depth=DEFAULT_SEARCH_DEPTH),
        "phase": "player",
        "winner": None,
        "canUndo": False,
    }
    assert game.snapshot() == initial
    assert game.undo() == 0
    with pytest.raises(ValueError):
        game.reply()
    with pytest.raises(ValueError):
        game.cancel_reply()

    game.play(14, 0)
    assert game.snapshot() == {
        "save": _save([(14, 0)], engine="model", depth=DEFAULT_SEARCH_DEPTH),
        "phase": "ai",
        "winner": None,
        "canUndo": False,
    }


@pytest.mark.parametrize(
    ("x", "y"), [(-1, 0), (0, -1), (15, 0), (0, 15), (True, 0), (0, 1.0), ("1", 1)]
)
def test_rejects_invalid_coordinates(x: object, y: object) -> None:
    game = WebGame()
    initial = game.snapshot()
    with pytest.raises(ValueError):
        game.play(x, y)
    assert game.snapshot() == initial


def test_rejects_occupied_square_without_advancing_turn() -> None:
    game = WebGame()
    game.restore(_save([(0, 0), (14, 14)]))
    initial = game.snapshot()
    for move in [(0, 0), (14, 14)]:
        with pytest.raises(ValueError, match="already has piece"):
            game.play(*move)
        assert game.snapshot() == initial


def test_pending_ai_rejects_other_operations() -> None:
    game = WebGame()
    game.play(0, 0)
    pending = game.snapshot()
    commands = (
        lambda: game.play(1, 1),
        game.undo,
        game.reset,
        lambda: game.select_engine("search"),
        lambda: game.select_depth(1),
        lambda: game.restore(_save()),
    )
    for command in commands:
        with pytest.raises(ValueError):
            command()
        assert game.snapshot() == pending


def test_black_overline_ends_game_and_undo_removes_one_move() -> None:
    moves = [
        move for i, x in enumerate([0, 1, 2, 4, 5]) for move in [(x, 0), (14, 2 * i)]
    ]
    game = WebGame()
    game.restore(_save(moves))
    before = game.snapshot()

    game.play(3, 0)
    terminal = {
        "save": _save([*moves, (3, 0)]),
        "phase": "ended",
        "winner": "b",
        "canUndo": True,
    }
    assert game.snapshot() == terminal
    with pytest.raises(ValueError):
        game.play(0, 14)
    with pytest.raises(ValueError):
        game.reply()

    restored = WebGame()
    restored.restore(game.snapshot()["save"])
    assert restored.snapshot() == terminal
    assert restored.undo() == 1
    assert restored.snapshot() == before


def test_white_win_after_reply_and_undo_removes_two_moves() -> None:
    moves = [move for x in range(4) for move in [(14, 2 * x), (x, 0)]]
    game = WebGame()
    game.restore(_save(moves, depth=1))
    before = game.snapshot()
    game.play(14, 8)
    elapsed = game.reply()

    assert elapsed > 0.0
    assert game.snapshot() == {
        "save": _save([*moves, (14, 8), (4, 0)], depth=1),
        "phase": "ended",
        "winner": "w",
        "canUndo": True,
    }
    assert game.undo() == 2
    assert game.snapshot() == before


def test_full_board_is_a_draw_and_reset_keeps_settings() -> None:
    black: list[Position] = []
    white: list[Position] = []
    # This stripe pattern fills the board without five in any direction.
    for y in range(SIZE):
        for x in range(SIZE):
            side = black if (x + 2 * y) % 4 < 2 else white
            side.append((x, y))
    moves = [move for pair in zip(black[:-1], white, strict=True) for move in pair]
    game = WebGame()
    game.restore(_save(moves, depth=4))
    assert game.snapshot()["phase"] == "player"
    game.play(*black[-1])
    assert game.snapshot() == {
        "save": _save([*moves, black[-1]], depth=4),
        "phase": "ended",
        "winner": None,
        "canUndo": True,
    }
    assert game.undo() == 1
    game.play(*black[-1])
    game.reset()
    assert game.snapshot() == {
        "save": _save(depth=4),
        "phase": "player",
        "winner": None,
        "canUndo": False,
    }


def test_engine_and_depth_changes_preserve_board() -> None:
    moves = [(0, 0), (14, 14)]
    game = WebGame()
    game.restore(_save(moves, engine="model"))
    game.select_engine("search")
    for depth in range(1, 6):
        game.select_depth(depth)
        assert game.snapshot()["save"] == _save(moves, depth=depth)
    game.select_engine("model")
    with pytest.raises(ValueError, match="Only the search engine"):
        game.select_depth(1)
    assert game.snapshot()["save"] == _save(moves, engine="model", depth=5)
    game.select_engine("search")
    assert game.snapshot()["save"] == _save(moves, depth=5)


@pytest.mark.parametrize("depth", [0, 6, -1, "3", 3.0, True, None])
def test_invalid_depth_keeps_settings(depth: object) -> None:
    game = WebGame()
    game.select_engine("search")
    before = game.snapshot()
    with pytest.raises(ValueError):
        game.select_depth(depth)
    assert game.snapshot() == before


@pytest.mark.parametrize("name", ["auto", "Model", None, 0, []])
def test_invalid_engine_keeps_settings(name: object) -> None:
    game = WebGame()
    before = game.snapshot()
    with pytest.raises(ValueError):
        game.select_engine(name)
    assert game.snapshot() == before


def test_model_load_failure_does_not_change_engine_or_consume_move(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_load() -> PolicyModel:
        raise OSError("Missing policy weights")

    with monkeypatch.context() as patch:
        patch.setattr(PolicyModel, "load", fail_load)
        game = WebGame()
        game.select_engine("search")
        before = game.snapshot()
        with pytest.raises(OSError, match="Missing policy weights"):
            game.select_engine("model")
        assert game.snapshot() == before

        game = WebGame()
        game.play(0, 0)
        pending = game.snapshot()
        with pytest.raises(OSError, match="Missing policy weights"):
            game.reply()
        assert game.snapshot() == pending
    game.reply()
    assert game.snapshot()["phase"] == "player"


@pytest.mark.parametrize("engine", ["model", "search"])
@pytest.mark.parametrize(
    "moves",
    [
        [(7, 7)],
        [(7, 7), (4, 5), (8, 7), (1, 14), (3, 3)],
        [(5, 7), (0, 0), (6, 7), (0, 2), (8, 7), (0, 4), (9, 7)],
    ],
    ids=["opening", "midgame", "block-broken-four"],
)
def test_resume_pending_move_matches_desktop_engine(
    engine: Engine, moves: list[Position]
) -> None:
    depth = 3
    board = Board((SIZE, SIZE))
    for move in moves:
        board = board.add(*move)
    desktop = (
        ModelEngine(PolicyModel.load()) if engine == "model" else MMSearch("w", depth)
    )
    next_board, _ = desktop(board)

    game = WebGame()
    saved = _save(moves, engine=engine, depth=depth)
    game.restore(saved)
    assert game.snapshot() == {
        "save": saved,
        "phase": "ai",
        "winner": None,
        "canUndo": False,
    }
    elapsed = game.reply()
    assert isinstance(elapsed, float) and elapsed > 0.0
    assert game.snapshot() == {
        "save": _save([*moves, next_board.last_piece.pos], engine=engine, depth=depth),
        "phase": "player",
        "winner": None,
        "canUndo": True,
    }
    with pytest.raises(ValueError):
        game.reply()
    assert game.undo() == 2
    assert game.snapshot()["save"] == _save(moves[:-1], engine=engine, depth=depth)


def test_search_reply_reports_nodes_without_changing_the_move(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    game = WebGame()
    game.restore(_save([(7, 7)], depth=5))
    engine = MMSearch("w", 5)
    _, expected = engine.best_next(Board((SIZE, SIZE)).add(7, 7))
    counts: list[int] = []
    timestamps: list[float] = []
    now = 0.0

    def clock() -> float:
        nonlocal now
        now += 0.03125
        return now

    def progress(nodes: int) -> None:
        assert game.snapshot()["phase"] == "ai"
        with pytest.raises(ValueError):
            game.reply()
        counts.append(nodes)
        timestamps.append(now)

    monkeypatch.setattr("gomoku.search.time.perf_counter", clock)
    game.reply(progress)
    assert game.snapshot()["save"]["moves"][-1] == list(expected.last_piece.pos)
    assert counts == sorted(set(counts))
    assert 2 < len(counts) < engine.iter_times
    assert counts[-1] == engine.iter_times
    assert all(finish - start >= 0.1 for start, finish in pairwise(timestamps[:-1]))


def test_failed_progress_callback_leaves_reply_pending_and_retriable() -> None:
    game = WebGame()
    game.restore(_save([(7, 7)], depth=1))
    before = game.snapshot()

    def fail_progress(nodes: int) -> None:
        raise RuntimeError("Cannot report progress")

    with pytest.raises(RuntimeError, match="Cannot report progress"):
        game.reply(fail_progress)
    assert game.snapshot() == before
    game.reply()
    assert game.snapshot()["phase"] == "player"


def test_cancel_reply_discards_only_the_pending_move() -> None:
    game = WebGame()
    game.restore(_save([(7, 7), (6, 6), (8, 8)], depth=5))
    assert game.cancel_reply() == 1
    assert game.snapshot() == {
        "save": _save([(7, 7), (6, 6)], depth=5),
        "phase": "player",
        "winner": None,
        "canUndo": True,
    }


def test_restore_and_snapshot_do_not_alias_move_arrays() -> None:
    game = WebGame()
    saved = _save([(0, 0), (14, 14)])
    game.restore(saved)
    snapshot = game.snapshot()
    assert snapshot == {
        "save": saved,
        "phase": "player",
        "winner": None,
        "canUndo": True,
    }
    saved["moves"][0][0] = 99
    snapshot["save"]["moves"].clear()
    assert game.snapshot()["save"]["moves"] == [[0, 0], [14, 14]]


@pytest.mark.parametrize(
    "changes",
    [
        {"version": 2},
        {"version": True},
        {"version": 1.0},
        {"engine": "auto"},
        {"depth": True},
        {"depth": 0},
        {"moves": "invalid"},
        {"moves": [[0, 0]] * (SIZE**2 + 1)},
        {"moves": [(0, 0)]},
        {"moves": [[0]]},
        {"moves": [[0, 0, 1]]},
        {"moves": [[0, 0], [True, 1]]},
        {"moves": [[0, 0], [0, 0]]},
        {"moves": [[0, 0], [0, 15]]},
        {"phase": "player"},
    ],
)
def test_invalid_save_is_rejected_atomically(changes: dict[str, object]) -> None:
    game = WebGame()
    game.restore(_save([(14, 0), (0, 14)], depth=4))
    before = game.snapshot()
    invalid = {**_save(engine="model", depth=1), **changes}
    with pytest.raises(ValueError):
        game.restore(invalid)
    assert game.snapshot() == before


@pytest.mark.parametrize("save", [None, [], {}, {"moves": []}])
def test_restore_requires_all_save_fields(save: object) -> None:
    with pytest.raises(ValueError):
        WebGame().restore(save)


def test_restore_rejects_history_continuing_past_a_win() -> None:
    winning = [move for x in range(5) for move in [(x, 0), (14, 2 * x)]]
    game = WebGame()
    initial = game.snapshot()
    with pytest.raises(ValueError, match="after the game ended"):
        game.restore(_save(winning))
    assert game.snapshot() == initial
