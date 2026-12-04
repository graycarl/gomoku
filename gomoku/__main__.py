"""Command line entry point: ``python -m gomoku`` or ``gomoku``."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from .app import App, EngineKind
from .model import SIZE

DEFAULT_SIZE = SIZE


@dataclass(frozen=True)
class Options:
    """Typed result of command line parsing."""

    size: int = DEFAULT_SIZE
    profile: bool = False
    engine: EngineKind = "auto"
    model_path: Path | None = None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gomoku", description="Gomoku game application"
    )
    parser.add_argument(
        "size",
        type=int,
        nargs="?",
        default=DEFAULT_SIZE,
        help="board size, e.g. 15 for a 15x15 board (default: %(default)s)",
    )
    parser.add_argument(
        "-p",
        "--profile",
        action="store_true",
        help="write cProfile stats to /tmp/gomoku/",
    )
    parser.add_argument(
        "--engine",
        choices=("auto", "model", "search"),
        default="auto",
        help="AI engine: auto uses the model on 15x15 and search otherwise",
    )
    parser.add_argument("--model", type=Path, help="override the 15x15 policy weights")
    return parser


def parse_args(argv: list[str] | None = None) -> Options:
    """Parse ``argv`` into a fully typed :class:`Options`."""
    parser = build_parser()
    args = parser.parse_args(argv)
    size = cast("int", args.size)
    engine = cast("EngineKind", args.engine)
    model_path = cast("Path | None", args.model)
    if size < 2:
        parser.error("board size must be at least 2")
    if (engine == "model" or model_path is not None) and size != SIZE:
        parser.error(f"the model requires a {SIZE}x{SIZE} board")
    if model_path is not None and engine == "search":
        parser.error("--model cannot be combined with --engine search")
    return Options(size, cast("bool", args.profile), engine, model_path)


def main(argv: list[str] | None = None) -> None:
    options = parse_args(argv)
    try:
        app = App(
            boardsize=options.size,
            profile=options.profile,
            engine=options.engine,
            model_path=options.model_path,
        )
    except (OSError, ValueError) as exc:
        build_parser().exit(1, f"gomoku: {exc}\n")
    app.run()


if __name__ == "__main__":
    main()
