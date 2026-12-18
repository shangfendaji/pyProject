"""命中 / 伤害 / 暴击结算。

d20 命中判定（≥AC 命中，自然 20 暴击、自然 1 失手），d6 伤害（暴击取满值）。
`CombatResolver` 是 `GameSession.resolver` 的正式实现：所有骰子与敌人 AI 都在
Host 侧的这里结算，客户端只发送意图。见 docs/specs/yefan123123/战斗系统.md。
由谢诗祺负责实现。
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from game.dice import RandomSource, RollResult, max_roll, roll
from game.enemy import choose_target, get_enemy_template

if TYPE_CHECKING:
    from game.character import PlayerCharacter
    from game.session import EnemyState

__all__ = [
    "AttackOutcome",
    "AttackRoll",
    "CombatError",
    "CombatResolver",
    "DamageRoll",
    "resolve_attack",
    "roll_attack",
    "roll_damage",
]


class CombatError(ValueError):
    """无效的战斗动作或战斗状态。"""


@dataclass(frozen=True)
class AttackRoll:
    """一次 d20 命中判定的原始结果。"""

    natural: int
    attack_bonus: int
    target_ac: int

    @property
    def total(self) -> int:
        """d20 自然值加命中修正。"""
        return self.natural + self.attack_bonus

    @property
    def is_critical(self) -> bool:
        return self.natural == 20

    @property
    def is_fumble(self) -> bool:
        return self.natural == 1

    @property
    def hit(self) -> bool:
        """自然 20 必命中、自然 1 必失手；其余按总值 ≥ AC 判定。"""
        if self.is_critical:
            return True
        if self.is_fumble:
            return False
        return self.total >= self.target_ac


@dataclass(frozen=True)
class DamageRoll:
    """伤害骰结果；`total` 已加上力量并截到不小于 0。"""

    dice: RollResult
    strength: int = 0
    critical: bool = False

    @property
    def total(self) -> int:
        return max(0, self.dice.total + self.strength)


@dataclass(frozen=True)
class AttackOutcome:
    """一次攻击的完整结果；未命中时 `damage` 为 None。"""

    attack: AttackRoll
    damage: DamageRoll | None

    @property
    def hit(self) -> bool:
        return self.attack.hit


def roll_attack(hit_bonus: int, target_ac: int,
                rng: RandomSource | None = None) -> AttackRoll:
    """掷一枚 d20 并套上命中修正，得到命中判定结果。"""
    natural = roll("d20", rng).total
    return AttackRoll(natural=natural, attack_bonus=hit_bonus, target_ac=target_ac)


def roll_damage(damage_dice: str, strength: int = 0, *,
                critical: bool = False,
                rng: RandomSource | None = None) -> DamageRoll:
    """掷伤害骰并加力量。暴击取满值，且不消耗随机数。"""
    if critical:
        result = max_roll(damage_dice)
    else:
        result = roll(damage_dice, rng)
    return DamageRoll(dice=result, strength=strength, critical=critical)


def resolve_attack(hit_bonus: int, damage_dice: str, strength: int,
                   target_ac: int, rng: RandomSource | None = None) -> AttackOutcome:
    """先做命中判定；仅命中后掷伤害（暴击取满值）。未命中不掷伤害骰。"""
    attack = roll_attack(hit_bonus, target_ac, rng)
    if not attack.hit:
        return AttackOutcome(attack=attack, damage=None)
    damage = roll_damage(
        damage_dice, strength, critical=attack.is_critical, rng=rng
    )
    return AttackOutcome(attack=attack, damage=damage)


def _format_attack(attacker: str, defender: str, outcome: AttackOutcome) -> str:
    """把一次攻击结果写成中文日志（不暴露随机源内部状态）。"""
    attack = outcome.attack
    if attack.is_fumble:
        return (
            f"{attacker} 攻击 {defender}：d20=1，失手，必定未命中"
            f"（AC {attack.target_ac}）。"
        )
    if not attack.hit:
        return (
            f"{attacker} 攻击 {defender}：d20={attack.natural} + 命中修正 "
            f"{attack.attack_bonus} = {attack.total}，未命中 AC {attack.target_ac}。"
        )
    damage = outcome.damage
    if damage is None:
        return f"{attacker} 命中 {defender}（AC {attack.target_ac}）。"
    modifier = f"（力量 {damage.strength:+d}）" if damage.strength else ""
    if attack.is_critical:
        return (
            f"{attacker} 攻击 {defender}：自然 20，暴击，命中 AC {attack.target_ac}；"
            f"伤害骰 {damage.dice.count}d{damage.dice.sides} 取满值 = "
            f"{damage.dice.total}{modifier}，共造成 {damage.total} 点伤害。"
        )
    return (
        f"{attacker} 攻击 {defender}：d20={attack.natural} + 命中修正 "
        f"{attack.attack_bonus} = {attack.total}，命中 AC {attack.target_ac}；"
        f"伤害骰 {damage.dice.total}{modifier}，共造成 {damage.total} 点伤害。"
    )


class CombatResolver:
    """权威战斗结算器，实现 `GameSession.resolver.resolve(action, actor, target)`。

    `resolve` 支持四种 action，全部返回 `{"log": [str, ...]}` 并在原对象上改 HP：
      - `attack`：玩家攻击 `EnemyState`；
      - `enemy_turn`：敌人按 AI 选目标并攻击玩家；
      - `heal`：玩家对玩家施放治疗（1d6 + 施术者力量）；
      - `revive`：玩家复活倒地玩家（恢复到最大 HP 的一半向上取整）。

    `rng` 默认是独立的 `random.Random()`，可注入固定种子或假随机源用于测试。
    """

    def __init__(self, rng: RandomSource | None = None) -> None:
        self.rng: RandomSource = rng if rng is not None else random.Random()

    def resolve(self, action: str, actor: Any, target: Any) -> dict[str, Any]:
        """按 action 分发结算。未知 action 抛出 CombatError。"""
        if action == "attack":
            return {"log": [self._player_attack(actor, target)]}
        if action == "enemy_turn":
            return {"log": self._enemy_turn(actor, target)}
        if action == "heal":
            return {"log": [self._heal(actor, target)]}
        if action == "revive":
            return {"log": [self._revive(actor, target)]}
        raise CombatError(f"未知战斗动作：{action!r}")

    def _player_attack(self, player: "PlayerCharacter", enemy: "EnemyState") -> str:
        if player.down:
            raise CombatError(f"{player.name} 已倒地，不能攻击。")
        if enemy.down:
            raise CombatError(f"{enemy.name} 已倒地，不能成为攻击目标。")
        stats = get_enemy_template(enemy.name)
        outcome = resolve_attack(
            player.hit_bonus,
            player.damage_dice,
            player.strength,
            int(stats["ac"]),
            self.rng,
        )
        if outcome.hit and outcome.damage is not None:
            enemy.hp = max(0, enemy.hp - outcome.damage.total)
        return _format_attack(player.name, enemy.name, outcome)

    def _enemy_turn(self, enemy: "EnemyState", players: list["PlayerCharacter"]) -> list[str]:
        if enemy.down:
            raise CombatError(f"{enemy.name} 已倒地，不能行动。")
        stats = get_enemy_template(enemy.name)
        target = choose_target(enemy, players)
        if target is None:
            return [f"{enemy.name} 行动：没有可攻击的存活玩家。"]
        outcome = resolve_attack(
            int(stats["attack"]),
            stats["damage_dice"],
            0,
            target.ac,
            self.rng,
        )
        if outcome.hit and outcome.damage is not None:
            target.take_damage(outcome.damage.total)
        return [_format_attack(enemy.name, target.name, outcome)]

    def _heal(self, actor: "PlayerCharacter", target: "PlayerCharacter") -> str:
        if target.down:
            return f"{actor.name} 治疗 {target.name}：目标已倒地，无法治疗，需要先复活。"
        if target.hp >= target.max_hp:
            return f"{actor.name} 治疗 {target.name}：HP 已满，没有效果。"
        dice_result: RollResult = roll("1d6", self.rng)
        amount = max(0, dice_result.total + actor.strength)
        actual = target.heal(amount)
        return (
            f"{actor.name} 治疗 {target.name}：1d6={dice_result.total} + 力量 "
            f"{actor.strength} = {amount}，实际恢复 {actual} 点 HP。"
        )

    def _revive(self, actor: "PlayerCharacter", target: "PlayerCharacter") -> str:
        if not target.down:
            return f"{actor.name} 对 {target.name} 使用复活：目标未倒地，没有效果。"
        restored = target.revive()
        return (
            f"{actor.name} 复活 {target.name}：恢复 {restored} 点 HP"
            f"（当前 {target.hp}/{target.max_hp}）。"
        )
