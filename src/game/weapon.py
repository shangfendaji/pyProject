"""武器。

武器决定命中加成、伤害骰与射程，分近战/远程；数据见 config.WEAPONS。
由谢诗祺负责实现（见 docs/specs/yefan123123/战斗系统.md）。

当前生产战斗路径通过 `PlayerCharacter.hit_bonus` / `damage_dice` 读取
config.WEAPONS 的数值，暂不调用本模块；射程计算已在此提供，射程强制校验
待 #11 接入棋盘坐标后启用。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from game import config

__all__ = [
    "Weapon",
    "all_weapons",
    "get_weapon",
    "in_attack_range",
    "manhattan_distance",
]

Position = Sequence[int]


@dataclass(frozen=True)
class Weapon:
    """一件武器在战斗中的只读数值。"""

    name: str
    kind: str
    hit_bonus: int
    damage_dice: str
    range: int

    @property
    def is_ranged(self) -> bool:
        """是否为远程武器。"""
        return self.kind == "远程"

    def can_reach(self, distance: int) -> bool:
        """给定非负距离，判断目标是否在射程内。"""
        return 0 <= distance <= self.range


def get_weapon(name: str) -> Weapon:
    """从 config.WEAPONS 读取并包装武器；未知武器抛出 ValueError。"""
    try:
        data = config.WEAPONS[name]
    except KeyError:
        raise ValueError(f"未知武器：{name}") from None
    return Weapon(
        name=name,
        kind=data["kind"],
        hit_bonus=int(data["hit_bonus"]),
        damage_dice=data["damage_dice"],
        range=int(data["range"]),
    )


def all_weapons() -> tuple[Weapon, ...]:
    """按 config 顺序返回全部武器。"""
    return tuple(get_weapon(name) for name in config.WEAPONS)


def manhattan_distance(a: Position, b: Position) -> int:
    """两格之间的曼哈顿距离（最大曼哈顿距离即路径格数）。"""
    return abs(int(a[0]) - int(b[0])) + abs(int(a[1]) - int(b[1]))


def in_attack_range(attacker_position: Position, target_position: Position,
                    weapon_range: int) -> bool:
    """目标是否在给定武器的最大曼哈顿射程内。"""
    distance = manhattan_distance(attacker_position, target_position)
    return weapon_range >= 0 and distance <= weapon_range
