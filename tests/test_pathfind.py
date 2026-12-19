"""enemy.pathfind：四邻域 BFS 的距离、阻挡、占位与确定性。"""

from game import config
from game.board import Cell
from game.enemy import pathfind

BLOCKED = config.TERRAIN_BLOCKED
DIFFICULT = config.TERRAIN_DIFFICULT


def grid(width, height):
    return {(x, y): Cell() for x in range(width) for y in range(height)}


def assert_path_is_walkable(path, cells, occupied=()):
    assert path is not None
    assert all(step in cells for step in path)
    assert all(cells[step].terrain != BLOCKED for step in path)
    assert not (set(path) & set(occupied))
    for first, second in zip(path, path[1:]):
        assert abs(first[0] - second[0]) + abs(first[1] - second[1]) == 1


def test_pathfind_returns_a_shortest_four_neighbor_path_in_open_grid():
    cells = grid(5, 5)
    path = pathfind(cells, (0, 0), (4, 3))

    assert path is not None and path[0] == (0, 0) and path[-1] == (4, 3)
    assert len(path) == 8  # 7 条四邻边 + 一个起点
    assert_path_is_walkable(path, cells)


def test_pathfind_can_go_around_occupied_center_cell():
    cells = grid(3, 3)
    path = pathfind(cells, (0, 1), (2, 1), occupied=[(1, 1)])

    assert path is not None and len(path) == 5
    assert (1, 1) not in path
    assert_path_is_walkable(path, cells, occupied=[(1, 1)])


def test_pathfind_returns_none_when_blocked_terrain_seals_the_goal():
    cells = grid(5, 3)
    for y in range(3):
        cells[(2, y)] = Cell(terrain=BLOCKED)

    assert pathfind(cells, (0, 1), (4, 1)) is None


def test_pathfind_will_not_enter_occupied_goal_but_allows_occupied_start():
    cells = grid(3, 1)
    assert pathfind(cells, (0, 0), (2, 0), occupied={(2, 0)}) is None

    # 起点在 occupied 中表示「自己是唯一被忽略的实体」；应从该格正常出发。
    path = pathfind(cells, (0, 0), (2, 0), occupied={(0, 0)})
    assert path is not None and path[0] == (0, 0) and path[-1] == (2, 0)


def test_pathfind_accepts_difficult_terrain_as_a_step():
    cells = grid(4, 2)
    cells[(1, 0)] = Cell(terrain=DIFFICULT)

    path = pathfind(cells, (0, 0), (2, 0))

    # 困难格仍可进入，BFS 按边数计；移动力消耗 2 由 session 负责。
    assert path == [(0, 0), (1, 0), (2, 0)]


def test_pathfind_rejects_blocked_or_missing_start_and_goal():
    cells = grid(3, 3)
    cells[(0, 0)] = Cell(terrain=BLOCKED)
    assert pathfind(cells, (0, 0), (2, 2)) is None

    cells = grid(3, 3)
    cells[(2, 2)] = Cell(terrain=BLOCKED)
    assert pathfind(cells, (0, 0), (2, 2)) is None
    assert pathfind(cells, (0, 0), (9, 9)) is None


def test_pathfind_never_uses_blocked_diagonal_shortcut():
    cells = grid(3, 3)
    cells[(1, 1)] = Cell(terrain=BLOCKED)

    path = pathfind(cells, (0, 0), (2, 2))

    assert path is not None and len(path) == 5  # 4 条边绕行；阻挡格两侧的对角捷径不可通过
    assert (1, 1) not in path
    assert_path_is_walkable(path, cells)


def test_pathfind_is_deterministic_for_equal_maps_and_inputs():
    cells = grid(5, 4)
    first = pathfind(cells, (0, 0), (4, 3))
    second = pathfind(cells, (0, 0), (4, 3))
    assert first == second

    start_goal = pathfind(cells, (2, 2), (2, 2))
    assert start_goal == [(2, 2)]
