"""Train a Gomoku policy locally within a configurable wall-clock budget."""

from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Self

import numpy as np
import torch
from numpy.typing import NDArray
from torch import Tensor, nn
from torch.nn import functional as F

from gomoku.model import (
    CELLS,
    CENTER,
    EMBED,
    HIDDEN,
    LINE_FEATURES,
    PATTERNS,
    VERSION,
    encode_lines,
)
from training.selfplay import Game, init_worker, play, tactics


class Network(nn.Module):
    """Trainable equivalent of the NumPy inference graph plus an auxiliary head."""

    center: Tensor
    features: Tensor

    def __init__(self) -> None:
        super().__init__()
        self.register_buffer("center", torch.from_numpy(CENTER))
        self.register_buffer("features", torch.from_numpy(LINE_FEATURES))
        self.embedding = nn.Parameter(torch.empty(PATTERNS, EMBED).normal_(std=0.03))
        self.line = nn.Linear(LINE_FEATURES.shape[1], EMBED, bias=False)
        self.local = nn.Linear(2 * EMBED + 1, HIDDEN)
        self.context = nn.Linear(2 * HIDDEN + 1, HIDDEN)
        self.mix = nn.Linear(HIDDEN, HIDDEN, bias=False)
        self.policy = nn.Linear(HIDDEN, 1, bias=False)
        self.value = nn.Linear(HIDDEN, 1)
        self.aux = nn.Linear(HIDDEN, 4)

    def forward(self, lines: Tensor, legal: Tensor) -> tuple[Tensor, Tensor, Tensor]:
        table = self.embedding + self.line(self.features)
        local = F.embedding_bag(lines.reshape(-1, 4), table, mode="sum")
        center = self.center.expand(legal.size(0), -1, -1)
        x = self.local(torch.cat((local.reshape(-1, CELLS, 2 * EMBED), center), -1))
        x = x.relu()
        masked = x * legal.unsqueeze(-1)
        count = legal.sum(dim=1, keepdim=True)
        pooled = torch.cat(
            (masked.amax(dim=1), masked.sum(dim=1) / count.clamp(min=1), count / CELLS),
            dim=1,
        )
        context = self.context(pooled).tanh()
        mixed = (self.mix(x) + context.unsqueeze(1)).relu()
        logits = self.policy(mixed).squeeze(-1).masked_fill(~legal, -1e4)
        return logits, self.value(context).squeeze(-1).tanh(), self.aux(x)

    @torch.no_grad()
    def weights(self) -> dict[str, NDArray[np.float32]]:
        weights = {"embedding": (self.embedding + self.line(self.features)).numpy()}
        for key in ("local", "context", "mix", "policy", "value"):
            layer = getattr(self, key)
            weights[f"{key}_w"] = layer.weight.T.detach().numpy()
            if layer.bias is not None:
                weights[f"{key}_b"] = layer.bias.detach().numpy()
        return weights


@dataclass(frozen=True, slots=True)
class Replay:
    lines: NDArray[np.uint16]
    legal: NDArray[np.bool_]
    auxiliary: NDArray[np.bool_]
    moves: NDArray[np.int16]
    probabilities: NDArray[np.float32]
    values: NDArray[np.float32]

    @classmethod
    def from_games(cls, games: list[Game]) -> Self:
        cells = np.concatenate([game.cells for game in games])
        legal = cells == 0
        # Avoid large transient arrays for the intermediate neighbor gathers.
        lines = np.empty((len(cells), CELLS, 2, 4), dtype=np.uint16)
        auxiliary = np.empty((len(cells), CELLS, 4), dtype=np.bool_)
        for start in range(0, len(cells), 256):
            batch = slice(start, start + 256)
            lines[batch] = encode_lines(cells[batch])
            wins, forks = tactics(cells[batch], lines[batch])
            auxiliary[batch] = np.concatenate((wins, forks), axis=-1)
        return cls(
            lines,
            legal,
            auxiliary,
            np.concatenate([game.moves for game in games]),
            np.concatenate([game.probabilities for game in games]),
            np.concatenate([game.values for game in games]),
        )


def _games(
    seeds: list[int], workers: int, depth: int, source: Path | None, deadline: float
) -> list[Game]:
    games = []
    with mp.get_context("spawn").Pool(workers, init_worker, (depth, source)) as pool:
        results = pool.imap(play, seeds)
        for _ in seeds:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                games.append(results.next(timeout=remaining))
            except mp.TimeoutError:
                break
    return games


def _loss(
    network: Network, data: Replay, indices: NDArray[np.intp]
) -> tuple[Tensor, Tensor, Tensor]:
    lines = torch.from_numpy(data.lines[indices]).long()
    legal = torch.from_numpy(data.legal[indices])
    auxiliary = torch.from_numpy(data.auxiliary[indices])
    targets = torch.from_numpy(data.moves[indices]).long()
    probs = torch.from_numpy(data.probabilities[indices])
    z = torch.from_numpy(data.values[indices])
    logits, values, aux_logits = network(lines, legal)
    log_probs = logits.log_softmax(dim=1)
    policy_loss = -(log_probs.gather(1, targets) * probs).sum(dim=1)

    # Maximize probability on the whole set of equally valid forcing moves.
    own, peer, fork = auxiliary[:, :, 0], auxiliary[:, :, 1], auxiliary[:, :, 2]
    forced = torch.where(
        own.any(dim=1, keepdim=True),
        own,
        torch.where(peer.any(dim=1, keepdim=True), peer, fork),
    )
    forced_loss = -log_probs.masked_fill(~forced, -1e4).logsumexp(dim=1)
    policy_loss = torch.where(forced.any(dim=1), 2 * forced_loss, policy_loss).mean()
    aux_loss = F.binary_cross_entropy_with_logits(
        aux_logits, auxiliary.float(), reduction="none"
    )
    aux_loss = (aux_loss * (1 + 15 * auxiliary) * legal.unsqueeze(-1)).mean()
    return policy_loss, F.mse_loss(values, z), aux_loss


def _save(network: Network, path: Path) -> None:
    temp = path.with_suffix(".tmp")
    with temp.open("wb") as stream:
        np.savez_compressed(
            stream, allow_pickle=False, version=np.array(VERSION), **network.weights()
        )
    os.replace(temp, path)


def _report(record: dict[str, object], path: Path) -> None:
    line = json.dumps(record, sort_keys=True)
    print(line, flush=True)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(line + "\n")


def _fit(
    network: Network,
    optimizer: torch.optim.Optimizer,
    current: Replay,
    anchors: list[Replay],
    args: argparse.Namespace,
    rng: np.random.Generator,
    deadline: float,
    checkpoint: Path,
) -> tuple[int, list[float]]:
    total_steps = 0
    partial = checkpoint.with_name(f"{checkpoint.stem}-partial.npz")
    averages: list[float] = []
    for _ in range(args.epochs):
        indices = rng.permutation(len(current.values))
        sums = np.zeros(3, dtype=np.float64)
        steps = 0
        for batch in range(0, indices.size, args.batch):
            if time.monotonic() >= deadline:
                break
            rows = indices[batch : batch + args.batch]
            policy, value, tactical = _loss(network, current, rows)
            if anchors:
                anchor = anchors[total_steps % len(anchors)]
                old_rows = rng.integers(len(anchor.values), size=max(1, rows.size // 2))
                old_policy, old_value, old_tactical = _loss(network, anchor, old_rows)
                policy = (2 * policy + old_policy) / 3
                value = (2 * value + old_value) / 3
                tactical = (2 * tactical + old_tactical) / 3
            loss = policy + 0.55 * value + 1.3 * tactical
            optimizer.zero_grad(set_to_none=True)
            torch.autograd.backward(loss)
            optimizer.step()
            sums += [part.detach().item() for part in (policy, value, tactical)]
            steps += 1
            total_steps += 1
        if steps:
            _save(network, partial)
            averages = (sums / steps).tolist()
        if time.monotonic() >= deadline:
            break
    if total_steps:
        os.replace(partial, checkpoint)
    return total_steps, averages


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="new run directory")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--seconds", type=float, default=5400)
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--threads", type=int, default=6, help="Torch CPU threads")
    parser.add_argument("--bootstrap-games", type=int, default=1800)
    parser.add_argument("--teacher-depth", type=int, default=2)
    parser.add_argument(
        "--rounds", type=int, default=4, help="network self-play rounds"
    )
    parser.add_argument(
        "--games", type=int, default=1100, help="games per network round"
    )
    parser.add_argument("--epochs", type=int, default=5)
    parser.add_argument("--batch", type=int, default=128)
    args = parser.parse_args()
    if not 10 <= args.seconds <= 6 * 3600:
        parser.error("--seconds must be between 10 and 21600")
    for name in (
        "workers",
        "threads",
        "teacher_depth",
        "bootstrap_games",
        "games",
        "epochs",
        "batch",
    ):
        if getattr(args, name) < 1:
            parser.error(f"--{name.replace('_', '-')} must be positive")
    if args.rounds < 0:
        parser.error("--rounds cannot be negative")
    return args


def main() -> None:
    args = _arguments()
    started = time.monotonic()
    # Reserve a small margin for worker shutdown and atomic checkpoint writes.
    deadline = started + args.seconds - 3
    args.out.mkdir(parents=True)
    log = args.out / "training.jsonl"
    args.out = args.out.resolve()
    _report({"event": "start", **vars(args), "out": str(args.out)}, log)
    os.environ.setdefault("VECLIB_MAXIMUM_THREADS", "1")
    os.environ.setdefault("OMP_NUM_THREADS", "1")
    torch.set_num_threads(args.threads)
    torch.manual_seed(args.seed)
    rng = np.random.default_rng(args.seed)
    network = Network()
    optimizer = torch.optim.AdamW(network.parameters(), lr=0.002)
    source: Path | None = None
    anchors: list[Replay] = []
    for iteration in range(args.rounds + 1):
        remaining = deadline - time.monotonic()
        if remaining < 4:
            break
        count = args.games if iteration else args.bootstrap_games
        # Leave time for fitting if a generation phase reaches its time limit.
        generation_end = deadline - max(3, remaining * 0.30)
        seeds = rng.integers(0, 2**63, size=count).tolist()
        games = _games(seeds, args.workers, args.teacher_depth, source, generation_end)
        if not games:
            break
        positions = sum(len(game.values) for game in games)
        _report(
            {
                "event": "generated",
                "round": iteration,
                "games": len(games),
                "positions": positions,
                "elapsed_seconds": time.monotonic() - started,
            },
            log,
        )
        current = Replay.from_games(games)
        del games
        checkpoint = args.out / f"round-{iteration:02}.npz"
        steps, losses = _fit(
            network, optimizer, current, anchors, args, rng, deadline, checkpoint
        )
        if not steps:
            break
        _report(
            {
                "event": "checkpoint",
                "round": iteration,
                "steps": steps,
                "losses_policy_value_tactical": losses,
                "elapsed_seconds": time.monotonic() - started,
            },
            log,
        )
        source = checkpoint
        anchors = [anchors[0], current] if iteration else [current]
    _report(
        {
            "event": "done",
            "latest_checkpoint": source.name if source else None,
            "elapsed_seconds": time.monotonic() - started,
        },
        log,
    )
    if source is None:
        raise SystemExit("The budget expired before a checkpoint could be trained.")


if __name__ == "__main__":
    main()
