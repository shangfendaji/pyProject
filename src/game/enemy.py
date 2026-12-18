"""敌人与 AI。

敌人由权威服务器（Host）控制，AI 只在战斗阶段决策；数据见 config.ENEMIES。
由谢诗祺负责实现（见 docs/specs/yefan123123/战斗系统.md）。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from game import config

if TYPE_CHECKING:
    from game.character import PlayerCharacter

__all__ = ["choose_target", "get_enemy_template"]


def get_enemy_template(name: str) -> dict[str, Any]:
    """读取 config.ENEMIES 中的敌人模板；未知敌人抛出 ValueError。"""
    try:
        return config.ENEMIES[name]
    except KeyError:
        raise ValueError(f"未知敌人：{name}") from None


def choose_target(enemy: Any, players: list["PlayerCharacter"]) -> "PlayerCharacter | None":
    """选当前 HP 最低的存活玩家；HP 并列时选 seat 较小者。

    只读玩家状态，不移动、不攻击。没有存活玩家时返回 None。倒地的敌人不会
    选择目标。
    """
    if getattr(enemy, "down", False):
        return None
    alive = [player for player in players if not player.down]
    if not alive:
        return None
    return min(alive, key=lambda player: (player.hp, player.seat))
