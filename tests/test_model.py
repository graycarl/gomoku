from pathlib import Path

import numpy as np
import pytest

from gomoku.app import build_engine
from gomoku.board import Board, Piece, Position
from gomoku.model import CELLS, SIZE, VERSION, ModelEngine, PolicyModel, encode_board
from gomoku.search import MMSearch


def build_board(*positions: Position) -> Board:
    board = Board((SIZE, SIZE))
    for x, y in positions:
        board = board.add(x, y)
    return board


def test_default_engine_selection() -> None:
    assert isinstance(build_engine(SIZE), ModelEngine)
    assert isinstance(build_engine(7), MMSearch)
    assert isinstance(build_engine(SIZE, "search"), MMSearch)


def test_model_masks_occupied_cells_and_respects_rotation() -> None:
    positions = ((7, 7), (4, 5), (8, 7), (1, 14), (3, 3))
    board = build_board(*positions)
    rotated = build_board(*((y, SIZE - 1 - x) for x, y in positions))
    cells = np.stack((encode_board(board), encode_board(rotated)))
    assert cells[0, 7 * SIZE + 7] == 2  # Current player is white.
    assert cells[0, 5 * SIZE + 4] == 1
    logits, values = PolicyModel.load().predict(cells)
    assert logits.shape == (2, CELLS)
    assert np.isneginf(logits[cells != 0]).all()
    assert np.isfinite(logits[cells == 0]).all()
    assert np.all(np.abs(values) <= 1)
    np.testing.assert_allclose(values[0], values[1], atol=1e-5)
    np.testing.assert_allclose(
        logits[1].reshape(SIZE, SIZE),
        np.rot90(logits[0].reshape(SIZE, SIZE)),
        atol=1e-4,
    )


def test_model_wins_without_calling_search(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail_search(engine: MMSearch, board: Board, depth: int = 1) -> None:
        pytest.fail("A policy move must not invoke negamax")

    monkeypatch.setattr(MMSearch, "best_next", fail_search)
    board = build_board((7, 7), (0, 0), (8, 7), (0, 2), (9, 7), (0, 4), (10, 7), (0, 6))
    following, _ = ModelEngine(PolicyModel.load())(board)
    assert following.last_piece.pos in {(6, 7), (11, 7)}
    assert following.step == board.step + 1


def test_model_blocks_a_broken_four() -> None:
    board = build_board((0, 0), (5, 7), (0, 2), (6, 7), (0, 4), (8, 7), (0, 6), (9, 7))
    following, _ = ModelEngine(PolicyModel.load())(board)
    assert following.last_piece.pos == (7, 7)


def test_model_preserves_terminal_boards() -> None:
    won = build_board(
        (7, 7), (0, 0), (8, 7), (0, 2), (9, 7), (0, 4), (10, 7), (0, 6), (11, 7)
    )
    pieces = tuple(
        Piece("b" if (x + 2 * y) % 4 < 2 else "w", x, y)
        for y in range(SIZE)
        for x in range(SIZE)
    )
    full = Board((SIZE, SIZE), pieces, CELLS)
    engine = ModelEngine(PolicyModel.load())
    assert engine(won)[0] is won
    assert engine(full)[0] is full


def test_invalid_checkpoint_is_reported(tmp_path: Path) -> None:
    path = tmp_path / "incomplete.npz"
    np.savez(path, version=np.array(VERSION))
    with pytest.raises(ValueError, match="Invalid policy checkpoint"):
        PolicyModel.load(path)
