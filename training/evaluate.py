"""Evaluate direct policy inference in color-swapped matches on held-out openings."""

from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import time
from pathlib import Path

import numpy as np

from gomoku.model import CELLS, SIZE, ModelEngine, PolicyModel, encode_lines
from gomoku.search import MMSearch, _geometry
from training.selfplay import init_worker, opening, play, tactics

_GEOMETRY = _geometry((SIZE, SIZE))
_model: ModelEngine
_opponent: ModelEngine | MMSearch


def _init_match(model: Path, opponent: Path | None, depth: int) -> None:
    global _model, _opponent
    _model = ModelEngine(PolicyModel.load(model))
    _opponent = (
        ModelEngine(PolicyModel.load(opponent)) if opponent else MMSearch("b", depth)
    )


def _pair(seed: int) -> list[tuple[str, int, int, list[float], list[float]]]:
    rng = np.random.default_rng(seed)
    initial = opening(rng, int(rng.integers(3, 7)))
    results = []
    for model_color in ("b", "w"):
        board = initial
        bitboards = {"b": 0, "w": 0}
        for piece in board.pieces:
            bitboards[piece.color] |= _GEOMETRY.bit(*piece.pos)
        outcome = 0
        policy_ms: list[float] = []
        opponent_ms: list[float] = []
        while board.step < CELLS:
            turn = board.next_color
            start = time.perf_counter()
            if turn == model_color:
                board, _ = _model(board)
                policy_ms.append(1000 * (time.perf_counter() - start))
            else:
                if isinstance(_opponent, MMSearch):
                    _, board = _opponent.best_next(board)
                else:
                    board, _ = _opponent(board)
                opponent_ms.append(1000 * (time.perf_counter() - start))
            bitboards[turn] |= _GEOMETRY.bit(*board.last_piece.pos)
            if _GEOMETRY.has_five(bitboards[turn]):
                outcome = 1 if turn == model_color else -1
                break
        results.append((model_color, outcome, board.step, policy_ms, opponent_ms))
    return results


def _match(args: argparse.Namespace, deadline: float) -> dict[str, object]:
    rng = np.random.default_rng(args.seed)
    seeds = rng.integers(0, 2**63, size=args.pairs).tolist()
    games = []
    with mp.get_context("spawn").Pool(
        args.workers, _init_match, (args.model, args.opponent, args.depth)
    ) as pool:
        results = pool.imap(_pair, seeds)
        for _ in seeds:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                games.extend(results.next(timeout=remaining))
            except mp.TimeoutError:
                break

    def record(indices: list[int]) -> dict[str, int]:
        return {
            "wins": indices.count(1),
            "draws": indices.count(0),
            "losses": indices.count(-1),
        }

    def latency(move_times: list[float]) -> dict[str, float] | None:
        if not move_times:
            return None
        median, p95 = np.percentile(move_times, [50, 95])
        return {"median": round(float(median), 3), "p95": round(float(p95), 3)}

    outcomes = [result for _, result, _, _, _ in games]
    return {
        "opponent": str(args.opponent)
        if args.opponent
        else f"negamax-depth-{args.depth}",
        "opening_seed": args.seed,
        "opening_pairs_requested": args.pairs,
        "opening_pairs_completed": len(games) // 2,
        "total": record(outcomes),
        "as_black": record(
            [result for color, result, _, _, _ in games if color == "b"]
        ),
        "as_white": record(
            [result for color, result, _, _, _ in games if color == "w"]
        ),
        "mean_plies": round(sum(ply for _, _, ply, _, _ in games) / len(games), 2)
        if games
        else None,
        "model_move_ms": latency([ms for _, _, _, times, _ in games for ms in times]),
        "opponent_move_ms": latency(
            [ms for _, _, _, _, times in games for ms in times]
        ),
    }


def _tactical(args: argparse.Namespace, deadline: float) -> dict[str, object]:
    rng = np.random.default_rng(args.seed + 1)
    model = PolicyModel.load(args.model)
    names = ("win_now", "unique_block", "winning_fork")
    totals = np.zeros(3, dtype=np.int64)
    successes = totals.copy()
    completed = 0
    init_worker(1, None)
    for seed in rng.integers(0, 2**63, size=args.tactical_games):
        if time.monotonic() >= deadline:
            break
        game = play(int(seed))
        lines = encode_lines(game.cells)
        logits, _ = model.predict(game.cells, lines)
        move = logits.argmax(axis=1)
        wins, forks = tactics(game.cells, lines)
        own, peer = wins[:, :, 0], wins[:, :, 1]
        own_win, peer_win = own.any(axis=1), peer.any(axis=1)
        for i, (eligible, targets) in enumerate(
            (
                (own_win, own),
                (~own_win & (peer.sum(axis=1) == 1), peer),
                (~own_win & ~peer_win & forks[:, :, 0].any(axis=1), forks[:, :, 0]),
            )
        ):
            totals[i] += eligible.sum()
            successes[i] += (eligible & targets[np.arange(len(move)), move]).sum()
        completed += 1
    return {
        "games": completed,
        "seed": args.seed + 1,
        "positions": {
            name: {"correct": int(hit), "total": int(total)}
            for name, hit, total in zip(names, successes, totals, strict=True)
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path)
    baseline = parser.add_mutually_exclusive_group()
    baseline.add_argument("--opponent", type=Path)
    baseline.add_argument("--depth", type=int, default=2)
    parser.add_argument("--seed", type=int, default=91546)
    parser.add_argument("--pairs", type=int, default=40)
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--seconds", type=float, default=600)
    parser.add_argument("--tactical-games", type=int, default=0)
    args = parser.parse_args()
    if (
        min(args.workers, args.seconds, args.depth) <= 0
        or min(args.pairs, args.tactical_games, args.seed) < 0
    ):
        parser.error("invalid evaluation settings")
    start = time.monotonic()
    # Fail before starting workers; failing pool initializers would respawn.
    try:
        PolicyModel.load(args.model)
        if args.opponent:
            PolicyModel.load(args.opponent)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    deadline = start + args.seconds
    result: dict[str, object] = {"model": str(args.model)}
    if args.pairs:
        result["match"] = _match(args, deadline)
    if args.tactical_games:
        result["tactics"] = _tactical(args, deadline)
    result["elapsed_seconds"] = round(time.monotonic() - start, 2)
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
