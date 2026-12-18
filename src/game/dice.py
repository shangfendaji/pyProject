"""NdX 骰子（d6 / d20）。

提供 `NdX` 记法（如 `2d6`）的解析与掷骰；命中用 d20、伤害用 d6。
随机源可注入（任何提供 `randint(a, b)` 的对象），便于测试和复现。
由谢诗祺负责实现（见 docs/specs/yefan123123/战斗系统.md）。
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass
from typing import Protocol

__all__ = [
    "DiceError",
    "RandomSource",
    "RollResult",
    "max_roll",
    "parse_dice",
    "roll",
]

_DICE_NOTATION = re.compile(r"^(\d*)[dD](\d+)$")


class RandomSource(Protocol):
    """掷骰只需要一个 `randint` 方法；`random.Random` 天然满足。"""

    def randint(self, a: int, b: int) -> int: ...


class DiceError(ValueError):
    """骰子记法无效。"""


@dataclass(frozen=True)
class RollResult:
    """一次掷骰的结果。`values` 保留每一颗骰的自然值。"""

    count: int
    sides: int
    values: tuple[int, ...]

    @property
    def total(self) -> int:
        """所有骰子点数之和。"""
        return sum(self.values)

    @property
    def maximum(self) -> int:
        """该记法能取得的最大总和。"""
        return self.count * self.sides


def parse_dice(notation: str) -> tuple[int, int]:
    """把 `NdX` 记法解析成 `(count, sides)`；省略 N 时视为 1。

    Raises:
        DiceError: 记法为空、缺失面数、骰数不为正或面数小于 2。
    """
    if not isinstance(notation, str):
        raise DiceError(f"骰子记法必须是字符串：{notation!r}")
    match = _DICE_NOTATION.fullmatch(notation.strip())
    if match is None:
        raise DiceError(f"无效的骰子记法：{notation!r}")
    count_text, sides_text = match.groups()
    count = int(count_text) if count_text else 1
    sides = int(sides_text)
    if count <= 0:
        raise DiceError(f"骰子数量必须大于 0：{notation!r}")
    if sides < 2:
        raise DiceError(f"骰子面数至少为 2：{notation!r}")
    return count, sides


def roll(notation: str, rng: RandomSource | None = None) -> RollResult:
    """按记法逐骰掷出 1..sides 的值；不传 rng 时使用 `random` 模块。"""
    count, sides = parse_dice(notation)
    source = random if rng is None else rng
    values = tuple(source.randint(1, sides) for _ in range(count))
    return RollResult(count=count, sides=sides, values=values)


def max_roll(notation: str) -> RollResult:
    """取该记法的满值（暴击用），不消耗任何随机数。"""
    count, sides = parse_dice(notation)
    return RollResult(count=count, sides=sides, values=(sides,) * count)
