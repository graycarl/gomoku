"""Generate games between copies of the teacher or a frozen policy snapshot."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from gomoku.board import Board
from gomoku.model import (
    CELLS,
    FOLLOW_UPS,
    LINE_FEATURES,
    SIZE,
    PolicyModel,
    encode_board,
    encode_lines,
)
from gomoku.search import MMSearch, _geometry, _winning_points

WIDTH = 8
_GEOMETRY = _geometry((SIZE, SIZE))


@dataclass(frozen=True, slots=True)
class Game:
    cells: NDArray[np.uint8]
    moves: NDArray[np.int16]
    probabilities: NDArray[np.float32]
    values: NDArray[np.float32]


def opening(rng: np.random.Generator, length: int) -> Board:
    """Center first, then sample a short nearby opening without making a five."""
    board = Board((SIZE, SIZE))
    if length == 0:
        return board
    board = board.add(SIZE // 2, SIZE // 2)
    for _ in range(length - 1):
        candidates = sorted(board.get_candidate_positions())
        board = board.add(*candidates[int(rng.integers(len(candidates)))])
    return board


def tactics(
    cells: NDArray[np.uint8], lines: NDArray[np.uint16]
) -> tuple[NDArray[np.bool_], NDArray[np.bool_]]:
    """Dense targets: winning and fork moves for both colors, independent of turn."""
    legal = (cells == 0)[..., None]
    wins = np.any(_WIN_PATTERN[lines], axis=-1) & legal
    forks = (FOLLOW_UPS[lines].sum(axis=-1, dtype=np.uint8) >= 2) & legal & ~wins
    return wins, forks


_WIN_PATTERN = LINE_FEATURES[:, 0] > 0


def _bits(board: Board) -> tuple[int, int]:
    own = peer = 0
    turn = board.next_color
    for piece in board.pieces:
        bit = _GEOMETRY.bit(*piece.pos)
        if piece.color == turn:
            own |= bit
        else:
            peer |= bit
    return own, peer


def _tactical_targets(
    wins: NDArray[np.bool_], forks: NDArray[np.bool_], logits: NDArray[np.float32]
) -> NDArray[np.intp]:
    for choices in (wins[:, 0], wins[:, 1], forks[:, 0]):
        indices = np.flatnonzero(choices)
        if indices.size:
            return indices[np.argsort(logits[indices])[-WIDTH:]]
    return np.empty(0, dtype=np.intp)


def improve_policy(
    board: Board, cells: NDArray[np.uint8], model: PolicyModel
) -> tuple[NDArray[np.intp], NDArray[np.float32]]:
    """Improve a prior with exact shallow tactics and successor network values."""
    lines = encode_lines(cells[None])
    logits, _ = model.predict(cells[None], lines)
    wins, forks = tactics(cells[None], lines)
    prior = logits[0]
    force = _tactical_targets(wins[0], forks[0], prior)
    if force.size:
        return force, np.full(force.size, 1 / force.size, dtype=np.float32)

    neighbors = board.get_candidate_positions()
    candidates = np.array([y * SIZE + x for x, y in neighbors], dtype=np.intp)
    # Consider every opponent fork point as a defense candidate, even when the
    # policy ranks it low. The exact tactic check runs only during self-play.
    ordered = candidates[np.argsort(prior[candidates])]
    defenses = ordered[forks[0, ordered, 1]]
    rest = ordered[~forks[0, ordered, 1]]
    candidates = np.concatenate((rest, defenses))[-WIDTH:]
    children = np.broadcast_to(
        np.take(np.array([0, 2, 1], np.uint8), cells), (candidates.size, CELLS)
    ).copy()
    children[np.arange(candidates.size), candidates] = 2
    child_lines = encode_lines(children)
    _, values = model.predict(children, child_lines)
    child_wins, child_forks = tactics(children, child_lines)

    # With a check the opponent must answer it, not play their own fork. For a
    # single check verify the forced reply doesn't allow another fork either.
    checked = child_wins[:, :, 1].any(axis=1)
    unsafe = child_forks[:, :, 0].any(axis=1) & ~checked
    own, peer = _bits(board)
    empty = _GEOMETRY.mask ^ (own | peer)
    for i in np.flatnonzero(checked):
        move = int(candidates[i])
        bit = _GEOMETRY.bit(move % SIZE, move // SIZE)
        block = _winning_points(_GEOMETRY, own | bit) & (empty ^ bit)
        if block and not (block & (block - 1)):
            reply = _winning_points(_GEOMETRY, peer | block) & (empty ^ bit ^ block)
            # A forced block that creates an open four is only safe if we can win.
            unsafe[i] = bool(reply & (reply - 1)) and not bool(
                _winning_points(_GEOMETRY, own | bit) & (empty ^ bit ^ block)
            )

    # The policy is a prior, not the label: the value term can reorder moves.
    scores = 0.55 * prior[candidates] - 3 * values - 12 * unsafe.astype(np.float32)
    weights = np.exp(scores - scores.max())
    return candidates, weights / weights.sum()


_worker_model: PolicyModel | None = None
_worker_teacher: MMSearch


def init_worker(depth: int, model_path: Path | None) -> None:
    global _worker_model, _worker_teacher
    _worker_teacher = MMSearch("b", max_depth=depth)
    _worker_model = PolicyModel.load(model_path) if model_path is not None else None


def play(seed: int) -> Game:
    """Complete one free-style game, labeling both sides' moves and outcomes."""
    rng = np.random.default_rng(seed)
    board = opening(
        rng, int(rng.choice([0, 2, 3, 4, 5, 6], p=[0.04, 0.14, 0.23, 0.25, 0.23, 0.11]))
    )
    inputs, targets, probabilities, turns = [], [], [], []
    own, peer = _bits(board)
    outcome = 0
    while board.step < CELLS:
        cells = encode_board(board)
        empty = _GEOMETRY.mask ^ (own | peer)
        turn = 1 if board.next_color == "b" else -1
        force = (
            _winning_points(_GEOMETRY, own) | _winning_points(_GEOMETRY, peer)
        ) & empty
        if _worker_model is None:
            _, following = _worker_teacher.best_next(board)
            x, y = following.last_piece.pos
            choices = np.array([y * SIZE + x], dtype=np.intp)
            weights = np.ones(1, dtype=np.float32)
        else:
            choices, weights = improve_policy(board, cells, _worker_model)

        # A little early-game exploration diversifies reachable positions. The
        # improvement targets above are kept separate from the sampled move.
        if not force and 1 <= board.step < 14 and rng.random() < 0.10:
            available = sorted(board.get_candidate_positions())
            x, y = available[int(rng.integers(len(available)))]
        else:
            if board.step < 20 or rng.random() < 0.10:
                move = int(rng.choice(choices, p=weights))
            else:
                move = int(choices[weights.argmax()])
            x, y = move % SIZE, move // SIZE

        target = np.zeros(WIDTH, dtype=np.int16)
        distribution = np.zeros(WIDTH, dtype=np.float32)
        target[: choices.size] = choices
        distribution[: choices.size] = weights
        inputs.append(cells)
        targets.append(target)
        probabilities.append(distribution)
        turns.append(turn)
        board = board.add(x, y)
        own |= _GEOMETRY.bit(x, y)
        if _GEOMETRY.has_five(own):
            outcome = turn
            break
        own, peer = peer, own

    return Game(
        np.stack(inputs),
        np.stack(targets),
        np.stack(probabilities),
        np.asarray(turns, dtype=np.float32) * outcome,
    )
