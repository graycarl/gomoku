"""A fixed-size policy/value network; gameplay needs only NumPy, not Torch."""

from __future__ import annotations

import datetime
import time
from collections.abc import Mapping
from importlib.resources import files
from pathlib import Path
from typing import final
from zipfile import BadZipFile

import numpy as np
from numpy.lib.npyio import NpzFile
from numpy.typing import NDArray

from .board import DIRECTIONS, Board
from .score import winner

SIZE = 15
CELLS = SIZE**2
EMBED = 12
HIDDEN = 32
PATTERNS = 31 * 32 // 2
VERSION = 1

# Each half-line is a variable-length binary string, up to four cells long.
# An opposing stone or the board edge truncates it. Swapping the two halves
# represents the same pattern. All four directions share one embedding table.


def _tables() -> tuple[NDArray[np.uint16], NDArray[np.float32], NDArray[np.uint8]]:
    halves: list[tuple[int, ...]] = [()]
    for length in range(1, 5):
        halves.extend(
            tuple((bits >> i) & 1 for i in range(length)) for bits in range(1 << length)
        )
    half_ids = {half: i for i, half in enumerate(halves)}
    lookup = np.zeros((2, 256), dtype=np.uint16)
    for index in range(256):
        for side in (1, 2):
            half = []
            for k in range(4):
                cell = (index >> (2 * k)) & 3
                if cell not in (0, side):
                    break
                half.append(int(cell == side))
            lookup[side - 1, index] = half_ids[tuple(half)]

    features = np.zeros((PATTERNS, 8), dtype=np.float32)
    follow_ups = np.zeros(PATTERNS, dtype=np.uint8)
    for hi, right in enumerate(halves):
        for lo, left in enumerate(halves[: hi + 1]):
            index = hi * (hi + 1) // 2 + lo
            line = (*reversed(left), 1, *right)
            center = len(left)
            replies = set()
            for start in range(max(0, center - 4), min(center + 1, len(line) - 4)):
                gaps = [j for j in range(start, start + 5) if not line[j]]
                features[index, len(gaps)] += 1
                if len(gaps) == 1:
                    replies.add(gaps[0])
            follow_ups[index] = len(replies)
            features[index, 5:] = (
                len(replies),
                left[:2].count(1) + right[:2].count(1),
                (len(left) + len(right)) / 8,
            )
    features[:, :5] /= 5
    return lookup, features, follow_ups


HALF_IDS, LINE_FEATURES, FOLLOW_UPS = _tables()
_TRIANGLES = np.arange(31, dtype=np.uint16) * np.arange(1, 32, dtype=np.uint16) // 2
_RADIX = np.array([1, 4, 16, 64], dtype=np.uint8)


def _neighbors() -> NDArray[np.intp]:
    def neighbor(x: int, y: int) -> int:
        return y * SIZE + x if 0 <= x < SIZE and 0 <= y < SIZE else CELLS

    return np.array(
        [
            [
                [
                    [
                        neighbor(x + sign * k * dx, y + sign * k * dy)
                        for k in range(1, 5)
                    ]
                    for sign in (-1, 1)
                ]
                for dx, dy in DIRECTIONS
            ]
            for y in range(SIZE)
            for x in range(SIZE)
        ],
        dtype=np.intp,
    )


_NEIGHBORS = _neighbors()
_y, _x = np.mgrid[:SIZE, :SIZE]
CENTER: NDArray[np.float32] = (
    (1 - ((_y - SIZE // 2) ** 2 + (_x - SIZE // 2) ** 2) / (2 * (SIZE // 2) ** 2))
    .astype(np.float32)
    .reshape(CELLS, 1)
)


def encode_board(board: Board) -> NDArray[np.uint8]:
    """Return cells in row-major order: 0=empty, 1=to move, 2=opponent."""
    if board.size != (SIZE, SIZE):
        raise ValueError(f"The model requires a {SIZE}x{SIZE} board.")
    cells = np.zeros(CELLS, dtype=np.uint8)
    turn = board.next_color
    for piece in board.pieces:
        cells[piece.y * SIZE + piece.x] = 1 if piece.color == turn else 2
    return cells


def encode_lines(cells: NDArray[np.uint8]) -> NDArray[np.uint16]:
    """Batch of boards -> (batch, cell, color, direction) pattern IDs."""
    padded = np.pad(cells, ((0, 0), (0, 1)), constant_values=3)
    neighbors = padded[:, _NEIGHBORS]
    raw = (neighbors * _RADIX).sum(axis=-1, dtype=np.uint8)
    half = HALF_IDS[:, raw]
    a, b = half[..., 0], half[..., 1]
    result = np.add(_TRIANGLES[np.maximum(a, b)], np.minimum(a, b), dtype=np.uint16)
    return result.transpose(1, 2, 0, 3)


_WEIGHT_SHAPES = {
    "embedding": (PATTERNS, EMBED),
    "local_w": (2 * EMBED + 1, HIDDEN),
    "local_b": (HIDDEN,),
    "context_w": (2 * HIDDEN + 1, HIDDEN),
    "context_b": (HIDDEN,),
    "mix_w": (HIDDEN, HIDDEN),
    "policy_w": (HIDDEN, 1),
    "value_w": (HIDDEN, 1),
    "value_b": (1,),
}


@final
class PolicyModel:
    """Shared pattern embeddings, legal-cell pooling, and policy/value heads."""

    def __init__(self, weights: Mapping[str, NDArray[np.float32]]) -> None:
        for key, shape in _WEIGHT_SHAPES.items():
            array = weights[key]
            if (
                array.shape != shape
                or array.dtype != np.float32
                or not np.isfinite(array).all()
            ):
                raise ValueError(f"Invalid weight: {key}")
        self._weights = dict(weights)

    @classmethod
    def load(cls, path: Path | None = None) -> PolicyModel:
        """Load the bundled checkpoint or an explicit local .npz file."""
        source = path if path is not None else files("gomoku").joinpath("policy15.npz")
        try:
            with source.open("rb") as fd:
                archive = np.load(fd, allow_pickle=False)
                if not isinstance(archive, NpzFile):
                    raise ValueError("Expected a .npz policy checkpoint.")
                with archive:
                    version = archive["version"]
                    if version.shape != () or version.item() != VERSION:
                        raise ValueError("Unsupported policy checkpoint version.")
                    return cls({key: archive[key] for key in _WEIGHT_SHAPES})
        except (BadZipFile, KeyError, ValueError) as exc:
            raise ValueError(f"Invalid policy checkpoint {source}: {exc}") from exc

    def predict(
        self, cells: NDArray[np.uint8], lines: NDArray[np.uint16] | None = None
    ) -> tuple[NDArray[np.float32], NDArray[np.float32]]:
        """Return masked logits and a value in [-1, 1] for each input board."""
        legal = cells == 0
        weights = self._weights
        patterns = encode_lines(cells) if lines is None else lines
        local = weights["embedding"][patterns].sum(axis=3).reshape(-1, CELLS, 2 * EMBED)
        centered = np.broadcast_to(CENTER, (*legal.shape, 1))
        x = np.concatenate((local, centered), axis=-1)
        x = np.maximum(x @ weights["local_w"] + weights["local_b"], 0)
        masked = x * legal[..., None]
        count = legal.sum(axis=1, keepdims=True, dtype=np.float32)
        pooled = np.concatenate(
            (
                masked.max(axis=1),
                masked.sum(axis=1) / np.maximum(count, 1),
                count / CELLS,
            ),
            axis=1,
        )
        context = np.tanh(pooled @ weights["context_w"] + weights["context_b"])
        mixed = np.maximum(x @ weights["mix_w"] + context[:, None, :], 0)
        logits = (mixed @ weights["policy_w"])[..., 0]
        values = np.tanh((context @ weights["value_w"] + weights["value_b"])[:, 0])
        return np.where(legal, logits, -np.inf), values


@final
class ModelEngine:
    """Drop-in move selector that does one forward pass and no game-tree search."""

    def __init__(self, model: PolicyModel) -> None:
        self.model = model

    def __call__(self, board: Board) -> tuple[Board, datetime.timedelta]:
        start = time.perf_counter()
        cells = encode_board(board)
        if np.any(cells == 0) and winner(board) is None:
            logits, _ = self.model.predict(cells[None, :])
            move = int(np.argmax(logits[0]))
            board = board.add(move % SIZE, move // SIZE)
        return board, datetime.timedelta(seconds=time.perf_counter() - start)
