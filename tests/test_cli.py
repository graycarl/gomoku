from pathlib import Path

import pytest

from gomoku.__main__ import Options, parse_args


def test_defaults() -> None:
    options = parse_args([])
    assert options == Options(size=15, profile=False)


def test_overrides() -> None:
    options = parse_args(["7", "--profile"])
    assert options == Options(size=7, profile=True)


def test_model_options() -> None:
    args = parse_args(["--engine", "model", "--model", "weights.npz"])
    assert args == Options(engine="model", model_path=Path("weights.npz"))


@pytest.mark.parametrize(
    "argv",
    (
        ["7", "--engine", "model"],
        ["7", "--model", "weights.npz"],
        ["--engine", "search", "--model", "weights.npz"],
    ),
)
def test_incompatible_model_options(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        parse_args(argv)
    assert exc.value.code == 2
