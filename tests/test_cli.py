from pathlib import Path

import pytest

from gomoku.__main__ import Options, parse_args


def test_defaults() -> None:
    options = parse_args([])
    assert options == Options()


def test_explicit_fixed_size_and_overrides() -> None:
    options = parse_args(["15", "--profile", "--engine", "search"])
    assert options == Options(profile=True, engine="search")


def test_model_options() -> None:
    args = parse_args(["--engine", "model", "--model", "weights.npz"])
    assert args == Options(engine="model", model_path=Path("weights.npz"))


@pytest.mark.parametrize("size", ["1", "7", "19"])
def test_rejects_other_sizes(size: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        parse_args([size])
    assert exc.value.code == 2
    assert "requires a 15x15 board" in capsys.readouterr().err


def test_rejects_custom_weights_with_search() -> None:
    with pytest.raises(SystemExit) as exc:
        parse_args(["--engine", "search", "--model", "weights.npz"])
    assert exc.value.code == 2
