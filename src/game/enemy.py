"""敌人与 AI。

敌人由权威服务器（Host）控制，AI 只在战斗阶段决策；数据见 config.ENEMIES。
由谢诗祺负责实现（见 docs/specs/yefan123123/战斗系统.md 与 敌人占格与寻路.md）。

本模块只做纯计算：目标选择（射程 + 视线）、四邻域 BFS 最短路径；不改状态、
不掷骰子、不依赖 pygame / socket。移动和攻击的调用顺序由 GameSession 编排。
"""

from __future__ import annotations

from collections import deque
from typing import TYPE_CHECKING, Any, Iterable, Sequence, Tuple

from game import config
from game.weapon import manhattan_distance

if TYPE_CHECKING:
    from game.character import PlayerCharacter

__all__ = ["choose_target", "get_enemy_template", "pathfind"]

# 模块级类型别名是运行时求值，Py3.8 的 tuple 不支持下标，故用 typing.Tuple。
Position = Tuple[int, int]

# 固定顺序（上、右、下、左）保证相同输入下的 BFS 路径确定。
_DIRECTIONS: tuple[tuple[int, int], ...] = ((0, -1), (1, 0), (0, 1), (-1, 0))


def get_enemy_template(name: str) -> dict[str, Any]:
    """读取 config.ENEMIES 中的敌人模板；未知敌人抛出 ValueError。"""
    try:
        return config.ENEMIES[name]
    except KeyError:
        raise ValueError(f"未知敌人：{name}") from None


def _position_of(player: Any) -> Position:
    return (int(player.x), int(player.y))


def _is_blocked_terrain(cell: Any) -> bool:
    return cell.terrain == config.TERRAIN_BLOCKED


def choose_target(
    enemy: Any,
    players: list["PlayerCharacter"],
    cells: dict[Position, Any] | None = None,
) -> "PlayerCharacter | None":
    """选择本轮敌人要攻击的存活玩家。

    传入地图时，先筛出在敌人模板射程内且（远程）视线可见的存活玩家，
    再按「曼哈顿距离最近 → HP 最低 → seat 最小」排序。没有候选返回 None；
    目标选择不要求 BFS 可达。省略 cells 时保留旧版只按「HP 最低 → seat 最小」
    的行为，供不涉及地图的直接结算调用兼容。
    """
    if getattr(enemy, "down", False):
        return None
    alive = [player for player in players if not player.down]
    if not alive:
        return None
    if cells is None:
        return min(alive, key=lambda player: (player.hp, player.seat))

    enemy_x = getattr(enemy, "x", None)
    enemy_y = getattr(enemy, "y", None)
    if enemy_x is None or enemy_y is None:
        return None
    enemy_position = (int(enemy_x), int(enemy_y))
    enemy_range = int(get_enemy_template(enemy.name)["range"])

    # 局部导入：combat 在模块顶层导入本模块，避免循环导入。
    from game.combat import in_range_and_sight

    candidates = [
        player
        for player in alive
        if in_range_and_sight(
            enemy_position, _position_of(player), enemy_range, cells
        )
    ]
    if not candidates:
        return None
    return min(
        candidates,
        key=lambda player: (
            manhattan_distance(enemy_position, _position_of(player)),
            player.hp,
            player.seat,
        ),
    )


def pathfind(
    cells: dict[Position, Any],
    start: Sequence[int],
    goal: Sequence[int],
    occupied: Iterable[Sequence[int]] = (),
) -> list[Position] | None:
    """返回从 start 到 goal 的四邻域 BFS 最短路径（含两个端点）。

    ``occupied`` 中的格视为有人占据、不可进入（终点被占时返回 None）；起点即使
    出现在 occupied 中也被允许，调用方应为「自己以外的实体」。阻挡地形与地图外
    的格不可进入。困难地形在路径搜索中仍可进入、每条边计一步；移动力消耗由
    session 按目标格是否为困难地形扣 2 点。不存在路径时返回 None。
    """
    start_pos: Position = (int(start[0]), int(start[1]))
    goal_pos: Position = (int(goal[0]), int(goal[1]))
    blocked = {(int(point[0]), int(point[1])) for point in occupied}

    start_cell = cells.get(start_pos)
    if start_cell is None or _is_blocked_terrain(start_cell):
        return None
    goal_cell = cells.get(goal_pos)
    if goal_cell is None or _is_blocked_terrain(goal_cell):
        return None
    if goal_pos == start_pos:
        return [start_pos]
    if goal_pos in blocked:
        return None

    previous: dict[Position, Position | None] = {start_pos: None}
    queue: deque[Position] = deque([start_pos])
    while queue:
        current = queue.popleft()
        for dx, dy in _DIRECTIONS:
            nxt = (current[0] + dx, current[1] + dy)
            if nxt in previous:
                continue
            cell = cells.get(nxt)
            if cell is None or _is_blocked_terrain(cell):
                continue
            if nxt in blocked:
                continue
            previous[nxt] = current
            if nxt == goal_pos:
                path: list[Position] = []
                cursor: Position | None = goal_pos
                while cursor is not None:
                    path.append(cursor)
                    cursor = previous[cursor]
                path.reverse()
                return path
            queue.append(nxt)
    return None
