"""combat 的射程与视线：曼哈顿距离、阻挡地形、对称线和近战例外。"""

import pytest

from game import config
from game.board import Cell
from game.combat import in_range_and_sight, line_of_sight

BLOCKED = config.TERRAIN_BLOCKED
DIFFICULT = config.TERRAIN_DIFFICULT


def grid(width, height):
    return {(x, y): Cell() for x in range(width) for y in range(height)}


@pytest.mark.parametrize("start,goal", [((0, 0), (4, 2)), ((2, 3), (5, 3)), ((6, 0), (1, 5))])
def test_open_terrain_has_symmetric_line_of_sight(start, goal):
    cells = grid(7, 7)
    assert line_of_sight(start, goal, cells) is True
    assert line_of_sight(goal, start, cells) is True


def test_blocked_terrain_on_straight_line_blocks_in_both_directions():
    cells = grid(7, 7)
    cells[(3, 2)] = Cell(terrain=BLOCKED)

    assert line_of_sight((0, 2), (6, 2), cells) is False
    assert line_of_sight((6, 2), (0, 2), cells) is False
    # 同一张地图上不经过阻挡格的方向仍然通畅。
    assert line_of_sight((0, 0), (6, 0), cells) is True


def test_blocked_terrain_on_diagonal_blocks_symmetrically():
    cells = grid(7, 7)
    cells[(1, 1)] = Cell(terrain=BLOCKED)

    assert line_of_sight((0, 0), (3, 3), cells) is False
    assert line_of_sight((3, 3), (0, 0), cells) is False


def test_line_uses_intermediate_cells_not_only_endpoints_for_shallow_slope():
    cells = grid(7, 7)
    cells[(2, 1)] = Cell(terrain=BLOCKED)
    assert line_of_sight((0, 0), (4, 2), cells) is False
    assert line_of_sight((4, 2), (0, 0), cells) is False

    cells = grid(7, 7)
    cells[(1, 0)] = Cell(terrain=BLOCKED)  # 连线上相邻但不在 Bresenham 线格中
    assert line_of_sight((0, 0), (4, 2), cells) is True


def test_difficult_terrain_does_not_block_line_of_sight():
    cells = grid(7, 7)
    cells[(2, 2)] = Cell(terrain=DIFFICULT)
    cells[(3, 2)] = Cell(terrain=DIFFICULT)

    assert line_of_sight((0, 2), (5, 2), cells) is True


def test_range_is_checked_with_manhattan_distance_before_sight():
    cells = grid(7, 7)
    # (0,0)→(2,2) 的曼哈顿距离为 4，而不是欧氏/切比雪夫距离。
    assert in_range_and_sight((0, 0), (2, 2), 3, cells) is False
    assert in_range_and_sight((0, 0), (2, 2), 4, cells) is True


def test_ranged_attack_at_exact_range_needs_clear_line_of_sight():
    cells = grid(6, 3)
    assert in_range_and_sight((0, 1), (3, 1), 3, cells) is True
    cells[(1, 1)] = Cell(terrain=BLOCKED)
    assert in_range_and_sight((0, 1), (3, 1), 3, cells) is False
    # 超过最大射程时，即便视线完全畅通也不行。
    assert in_range_and_sight((0, 1), (4, 1), 3, grid(6, 3)) is False


def test_melee_range_one_does_not_require_line_of_sight():
    cells = {(0, 0): Cell(terrain=BLOCKED), (1, 0): Cell(terrain=BLOCKED)}
    assert in_range_and_sight((0, 0), (1, 0), 1, cells) is True
    assert in_range_and_sight((0, 0), (2, 0), 1, cells) is False


def test_negative_range_is_never_allowed():
    assert in_range_and_sight((0, 0), (0, 0), -1, grid(3, 3)) is False
