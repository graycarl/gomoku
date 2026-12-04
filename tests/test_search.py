from gomoku.board import Board, Position
from gomoku.score import winner
from gomoku.search import MMSearch


def build_board(moves: list[Position], size: Position = (9, 9)) -> Board:
    board = Board(size)
    for move in moves:
        board = board.add(*move)
    return board


def test_search_plays_center_on_empty_rectangular_board() -> None:
    board = Board((7, 5))
    _, next_board = MMSearch("b").best_next(board)
    assert next_board.last_piece.pos == (3, 2)
    assert next_board.last_piece.color == "b"
    assert board.pieces == ()


def test_search_wins_before_blocking() -> None:
    board = build_board([(i, y) for i in range(4) for y in (0, 2)])
    _, next_board = MMSearch("b").best_next(board)
    assert next_board.last_piece.pos == (4, 0)
    assert winner(next_board) == "b"


def test_search_extends_forced_blocks_past_nominal_depth() -> None:
    board = build_board(
        [(4, 1), (0, 0), (4, 2), (1, 0), (4, 3), (2, 0), (8, 8), (3, 0)]
    )
    engine = MMSearch("b", max_depth=1)
    _, next_board = engine.best_next(board)
    assert next_board.last_piece.pos == (4, 0)
    # Black's block creates a four, which White must block at (4, 4).
    assert engine.iter_times == 3


def test_search_uses_both_ends_of_an_open_four_as_winning_points() -> None:
    board = build_board([(2, 3), (0, 0), (3, 3), (0, 2), (4, 3), (0, 4)])
    _, next_board = MMSearch("b", max_depth=1).best_next(board)
    assert next_board.last_piece.pos in {(1, 3), (5, 3)}
    squares = {(x, y) for x, y, piece in next_board.iter_position() if piece is None}
    reply = next_board.add(8, 8)
    wins = {point for point in squares - {(8, 8)} if winner(reply.add(*point)) == "b"}
    assert len(wins) == 2


def test_search_finds_diagonal_win_on_rectangular_board() -> None:
    board = build_board(
        [(6, 0), (0, 0), (5, 1), (0, 2), (4, 2), (0, 4), (3, 3), (0, 6)], (7, 9)
    )
    _, next_board = MMSearch("b").best_next(board)
    assert next_board.last_piece.pos == (2, 4)
    assert winner(next_board) == "b"


def test_search_does_not_treat_the_next_row_as_a_horizontal_continuation() -> None:
    board = build_board(
        [(3, 0), (0, 2), (4, 0), (2, 3), (0, 1), (4, 4), (1, 1), (1, 5)], (5, 6)
    )
    engine = MMSearch("b", max_depth=1)
    _, next_board = engine.best_next(board)
    assert engine.iter_times > 1
    assert board.contains(*next_board.last_piece.pos)
    assert winner(next_board) is None


def test_search_returns_completed_game_unchanged() -> None:
    board = build_board([(i, y) for i in range(4) for y in (0, 2)] + [(4, 0)])
    _, next_board = MMSearch("w").best_next(board)
    assert next_board is board


def test_search_returns_full_board_unchanged() -> None:
    board = build_board([(x, y) for y in range(3) for x in range(3)], (3, 3))
    score, next_board = MMSearch("w").best_next(board)
    assert score == 0
    assert next_board is board
