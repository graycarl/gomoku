"""Selective negamax search on bitboards with forcing-move extensions."""

from __future__ import annotations

import datetime
import time
from collections.abc import Callable
from functools import lru_cache
from typing import final

from .board import Board, Color, Position

DEFAULT_SEARCH_DEPTH = 5

_MATE = 1_000_000
_INFINITY = 2 * _MATE
_MAX_EXTENSION = 7
_WIDTHS = (5, 6, 7, 8, 12)  # Branch limits in order of remaining depth.
_THREAT_BONUS = 450

# 1 = own stone, 0 = empty; the board edge is neither.
_PATTERNS = (
    ("01110", 850),
    ("011010", 650),
    ("010110", 650),
    ("001100", 80),
    ("01010", 75),
    ("010010", 55),
    ("00111", 125),
    ("11100", 125),
    ("01011", 105),
    ("11010", 105),
    ("01101", 105),
    ("10110", 105),
    ("10101", 105),
    ("00110", 25),
    ("01100", 25),
)


class _Geometry:
    """Map cells to bits, with a zero separator between neighboring rows."""

    def __init__(self, size: Position) -> None:
        width, height = size
        self.stride = width + 1
        self.mask = sum(((1 << width) - 1) << (self.stride * y) for y in range(height))
        self.directions = (1, self.stride, self.stride - 1, self.stride + 1)
        self.patterns = tuple(
            (
                tuple(i * d for i, cell in enumerate(pattern) if cell == "1"),
                tuple(i * d for i, cell in enumerate(pattern) if cell == "0"),
                weight,
            )
            for d in self.directions
            for pattern, weight in _PATTERNS
        )

    def bit(self, x: int, y: int) -> int:
        return 1 << (self.stride * y + x)

    def position(self, bit: int) -> Position:
        y, x = divmod(bit.bit_length() - 1, self.stride)
        return x, y

    def nearby(self, occupied: int) -> int:
        """Return the squares at most two rows and two columns from a stone."""
        across = occupied
        for _ in range(2):
            across = (across | (across << 1) | (across >> 1)) & self.mask
        stride = self.stride
        return (
            across
            | (across << stride)
            | (across >> stride)
            | (across << (2 * stride))
            | (across >> (2 * stride))
        ) & self.mask

    def has_five(self, stones: int) -> bool:
        for d in self.directions:
            pair = stones & (stones >> d)
            if pair & (pair >> (2 * d)) & (stones >> (4 * d)):
                return True
        return False


@lru_cache(maxsize=150_000)
def _winning_points(geometry: _Geometry, stones: int) -> int:
    """Find the missing bit of every five-cell run; callers mask occupied bits."""
    result = 0
    for d in geometry.directions:
        a, b = stones >> d, stones >> (2 * d)
        c, e = stones >> (3 * d), stones >> (4 * d)
        # Align the starts of five-cell windows, then shift to the missing cell.
        first_pair, last_pair = stones & a, c & e
        result |= a & b & last_pair
        result |= (stones & b & last_pair) << d
        result |= (first_pair & last_pair) << (2 * d)
        result |= (first_pair & b & e) << (3 * d)
        result |= (first_pair & b & c) << (4 * d)
    return result & geometry.mask


@lru_cache(maxsize=100_000)
def _heat(geometry: _Geometry, stones: int, empty: int) -> int:
    total = 0
    for required, gaps, weight in geometry.patterns:
        starts = stones >> required[0]
        for shift in required[1:]:
            starts &= stones >> shift
        if starts:
            for shift in gaps:
                starts &= empty >> shift
            total += starts.bit_count() * weight
    return total


@lru_cache(maxsize=8)
def _geometry(size: Position) -> _Geometry:
    return _Geometry(size)


class _Search:
    def __init__(self, geometry: _Geometry) -> None:
        self.geometry = geometry
        self.nodes = 0
        self.progress: Callable[[int], None] | None = None
        self.progress_at = 0.0
        self.reported_nodes = 0

    def negamax(
        self, own: int, peer: int, depth: int, alpha: int, beta: int, ply: int
    ) -> tuple[int, int]:
        self.nodes += 1
        # Sample the clock periodically rather than adding a clock call to every node.
        if self.progress is not None and self.nodes % 32 == 0:
            now = time.perf_counter()
            if now - self.progress_at >= 0.1:
                self.progress(self.nodes)
                self.progress_at = now
                self.reported_nodes = self.nodes
        geometry = self.geometry
        occupied = own | peer
        empty = geometry.mask ^ occupied
        if not empty:
            return 0, 0

        wins = _winning_points(geometry, own) & empty
        if wins:
            return _MATE - ply - 1, wins & -wins

        threats = _winning_points(geometry, peer) & empty
        if threats:
            block = threats & -threats
            if threats != block:
                return -_MATE + ply + 2, block
            if depth <= -_MAX_EXTENSION:
                return self.evaluate(own, peer, empty), block
            score, _ = self.negamax(
                peer, own | block, depth - 1, -beta, -alpha, ply + 1
            )
            return -score, block

        if depth <= 0:
            return self.evaluate(own, peer, empty), 0

        ranked: list[tuple[int, int]] = []
        candidates = geometry.nearby(occupied) & empty
        while candidates:
            move = candidates & -candidates
            candidates ^= move
            next_own, next_empty = own | move, empty ^ move
            next_wins = _winning_points(geometry, next_own) & next_empty
            if next_wins & (next_wins - 1):
                # The opponent has no immediate win and can only block one point.
                return _MATE - ply - 3, move
            priority = self.evaluate(next_own, peer, next_empty)
            ranked.append((priority + (_THREAT_BONUS if next_wins else 0), move))

        ranked.sort(reverse=True)
        width = _WIDTHS[min(depth, len(_WIDTHS)) - 1]
        best, choice = -_INFINITY, 0
        for _, move in ranked[:width]:
            score, _ = self.negamax(peer, own | move, depth - 1, -beta, -alpha, ply + 1)
            if -score > best:
                best, choice = -score, move
            alpha = max(alpha, best)
            if alpha >= beta:
                break
        return best, choice

    def evaluate(self, own: int, peer: int, empty: int) -> int:
        geometry = self.geometry
        score = _heat(geometry, own, empty) - _heat(geometry, peer, empty)
        # Reserve the top and bottom of the score range for tactical outcomes.
        return max(-_MATE // 2, min(score, _MATE // 2))


@final
class MMSearch:
    """Choose a move with bounded-width negamax and alpha-beta pruning."""

    def __init__(self, color: Color, max_depth: int = DEFAULT_SEARCH_DEPTH) -> None:
        if max_depth < 1:
            raise ValueError("Search depth must be positive.")
        self.color = color
        self.max_depth = max_depth
        self._search: _Search | None = None

    @property
    def iter_times(self) -> int:
        """Number of search nodes visited in the current or most recent search."""
        return self._search.nodes if self._search is not None else 0

    def __call__(self, board: Board) -> tuple[Board, datetime.timedelta]:
        start = time.perf_counter()
        _, best = self.best_next(board)
        elapsed = datetime.timedelta(seconds=time.perf_counter() - start)
        print(f"Searched {self.iter_times} nodes, using {elapsed}")
        return best, elapsed

    def best_next(
        self,
        board: Board,
        depth: int = 1,
        *,
        progress: Callable[[int], None] | None = None,
    ) -> tuple[int, Board]:
        """Return the score and next board, optionally reporting cumulative nodes.

        Reports are throttled during the search, with a final count on completion.
        """
        remaining = self.max_depth - depth + 1
        if remaining < 1 or depth < 1:
            raise ValueError("Starting depth is outside the search range.")
        geometry = _geometry(board.size)
        search = self._search = _Search(geometry)
        turn = board.next_color
        perspective = 1 if turn == self.color else -1
        own = peer = 0
        for piece in board.pieces:
            bit = geometry.bit(*piece.pos)
            if piece.color == turn:
                own |= bit
            else:
                peer |= bit

        if geometry.has_five(peer):
            return -perspective * _MATE, board
        if geometry.has_five(own):
            return perspective * _MATE, board
        if not (own | peer) and geometry.mask:
            width, height = board.size
            return 0, board.add(width // 2, height // 2)

        if progress is not None:
            search.progress = progress
            search.progress_at = time.perf_counter()
        try:
            score, bit = search.negamax(own, peer, remaining, -_INFINITY, _INFINITY, 0)
        finally:
            search.progress = None
        if progress is not None and search.reported_nodes != search.nodes:
            progress(search.nodes)
        return perspective * score, board.add(*geometry.position(bit)) if bit else board
