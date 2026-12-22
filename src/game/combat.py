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

from game import config
from game.dice import RandomSource, RollResult, max_roll, roll
from game.enemy import choose_target, get_enemy_template
from game.weapon import manhattan_distance

if TYPE_CHECKING:
    from game.character import PlayerCharacter
    from game.session import EnemyState

__all__ = [
    "AttackOutcome",
    "AttackRoll",
    "CombatError",
    "CombatResolver",
    "DamageRoll",
    "in_range_and_sight",
    "line_of_sight",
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


def _bresenham_cells(start: tuple[int, int], goal: tuple[int, int]):
    """按格心连线枚举 Bresenham 经过的格子（含两个端点）。

    先把端点规范化，使 A→B 与 B→A 得到同一组格子，保证视线对称。
    """
    x0, y0 = int(start[0]), int(start[1])
    x1, y1 = int(goal[0]), int(goal[1])
    if (x1, y1) < (x0, y0):
        x0, y0, x1, y1 = x1, y1, x0, y0
    dx = abs(x1 - x0)
    dy = -abs(y1 - y0)
    step_x = 1 if x0 < x1 else -1
    step_y = 1 if y0 < y1 else -1
    error = dx + dy
    while True:
        yield (x0, y0)
        if x0 == x1 and y0 == y1:
            return
        doubled = 2 * error
        if doubled >= dy:
            error += dy
            x0 += step_x
        if doubled <= dx:
            error += dx
            y0 += step_y


def line_of_sight(
    attacker_pos: tuple[int, int],
    target_pos: tuple[int, int],
    cells: dict[tuple[int, int], Any],
) -> bool:
    """格心连线上是否有阻挡地形；困难地形与角色不挡视线。"""
    for position in _bresenham_cells(attacker_pos, target_pos):
        cell = cells.get(position)
        if cell is not None and cell.terrain == config.TERRAIN_BLOCKED:
            return False
    return True


def in_range_and_sight(
    attacker_pos: tuple[int, int],
    target_pos: tuple[int, int],
    weapon_range: int,
    cells: dict[tuple[int, int], Any],
) -> bool:
    """先验曼哈顿射程；只有射程大于 1 的远程攻击才需要视线。"""
    distance = manhattan_distance(attacker_pos, target_pos)
    if weapon_range < 0 or distance > weapon_range:
        return False
    if weapon_range <= 1:
        return True
    return line_of_sight(attacker_pos, target_pos, cells)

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
    `cells` 可由 `GameSession` 通过 `bind_cells` 绑定；绑定后玩家攻击和敌人
    攻击都受曼哈顿射程与远程视线约束。未绑定地图时保留纯结算兼容路径。
    """

    def __init__(
        self,
        rng: RandomSource | None = None,
        cells: dict[tuple[int, int], Any] | None = None,
    ) -> None:
        self.rng: RandomSource = rng if rng is not None else random.Random()
        self.cells: dict[tuple[int, int], Any] | None = cells

    def bind_cells(self, cells: dict[tuple[int, int], Any]) -> None:
        """绑定当前对局地图，供射程、视线和目标筛选使用。"""
        self.cells = cells

    def resolve(
        self,
        action: str,
        actor: Any,
        target: Any,
        ability_id: str | None = None,
    ) -> dict[str, Any]:
        """按 action 分发结算。未知 action 抛出 CombatError。

        `skill` / `spell` 需用 `ability_id` 指定数据表条目；伤害类目标是
        `EnemyState`，治疗类目标是 `PlayerCharacter`。
        """
        if action == "attack":
            return {"log": [self._player_attack(actor, target)]}
        if action == "enemy_turn":
            return {"log": self._enemy_turn(actor, target)}
        if action == "heal":
            return {"log": [self._heal(actor, target)]}
        if action == "revive":
            return {"log": [self._revive(actor, target)]}
        if action in ("skill", "spell"):
            if ability_id is None:
                raise CombatError(f"{action} 需要指定技能/法术 id")
            return {"log": [self._use_ability(action, actor, target, ability_id)]}
        raise CombatError(f"未知战斗动作：{action!r}")

    def _player_attack(self, player: "PlayerCharacter", enemy: "EnemyState") -> str:
        if player.down:
            raise CombatError(f"{player.name} 已倒地，不能攻击。")
        if enemy.down:
            raise CombatError(f"{enemy.name} 已倒地，不能成为攻击目标。")
        if (
            self.cells is not None
            and getattr(enemy, "x", None) is not None
            and getattr(enemy, "y", None) is not None
        ):
            if not in_range_and_sight(
                (player.x, player.y),
                (enemy.x, enemy.y),
                player.weapon_range,
                self.cells,
            ):
                raise CombatError(
                    f"{player.name} 无法攻击 {enemy.name}：目标不在射程内或视线被阻挡"
                    f"（射程 {player.weapon_range}）。"
                )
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
        if (
            self.cells is not None
            and getattr(enemy, "x", None) is not None
            and getattr(enemy, "y", None) is not None
        ):
            target = choose_target(enemy, players, self.cells)
            no_target_log = f"{enemy.name} 行动：没有射程内且视线通畅的存活玩家。"
        else:
            target = choose_target(enemy, players)
            no_target_log = f"{enemy.name} 行动：没有可攻击的存活玩家。"
        if target is None:
            return [no_target_log]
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

    # ---- 技能 / 法术（v1.4） ----

    def _use_ability(
        self, action: str, actor: "PlayerCharacter", target: Any, ability_id: str
    ) -> str:
        """技能/法术结算：校验职业与目标 → 扣资源 → 治疗或 d20 命中伤害。

        资源不足、职业不可用、目标非法、超出射程都在扣费与掷骰前抛
        `CombatError`，保证「不足时拒绝且不掷骰不生效」。治疗类遇到倒地或
        满血目标时同样不消耗资源。伤害类的命中修正与伤害加值都取条目指定
        的属性调整值，不用武器命中。
        """
        entry = config.ability_entry(action, ability_id)
        label = config.ABILITY_ACTIONS[action]["label"]
        if entry is None:
            raise CombatError(f"未知{label}：{ability_id!r}")
        if actor.down:
            raise CombatError(f"{actor.name} 已倒地，不能使用{label}。")
        if actor.role not in entry["roles"]:
            raise CombatError(
                f"{actor.name}（{actor.role}）不能使用{label} {entry['name']}。"
            )
        self._check_ability_range(actor, target, entry, label)

        modifier = actor.ability_mod(entry["attribute"])
        if entry["kind"] == "heal":
            return self._use_heal(actor, target, entry, label, modifier, action)
        return self._use_damage(actor, target, entry, label, modifier, action)

    def _check_ability_range(
        self, actor: Any, target: Any, entry: dict, label: str
    ) -> None:
        """绑定地图且双方都有坐标时，按条目的 range 校验射程与视线。"""
        if self.cells is None:
            return
        target_x = getattr(target, "x", None)
        target_y = getattr(target, "y", None)
        if target_x is None or target_y is None:
            return
        weapon_range = int(entry.get("range", 1))
        if not in_range_and_sight(
            (actor.x, actor.y),
            (int(target_x), int(target_y)),
            weapon_range,
            self.cells,
        ):
            raise CombatError(
                f"{actor.name} 无法使用{label} {entry['name']}：目标不在射程内"
                f"或视线被阻挡（射程 {weapon_range}）。"
            )

    @staticmethod
    def _spend_ability_cost(
        actor: "PlayerCharacter", action: str, cost: int
    ) -> None:
        """按动作类型扣体力/魔力；不足由角色抛 ValueError，这里转 CombatError。"""
        spender = getattr(actor, config.ABILITY_ACTIONS[action]["spend"])
        try:
            spender(cost)
        except ValueError as exc:
            raise CombatError(str(exc)) from exc

    def _use_heal(
        self, actor: Any, target: Any, entry: dict, label: str,
        modifier: int, action: str,
    ) -> str:
        """治疗类：目标无效（倒地/满血）时不消耗资源，有效才扣费并掷治疗骰。"""
        prefix = f"{actor.name} 使用{label} {entry['name']} 治疗 {target.name}："
        if not hasattr(target, "heal"):
            raise CombatError(f"{target.name} 不是可治疗的目标。")
        if target.down:
            return f"{prefix}目标已倒地，无法治疗，需要先复活。"
        if target.hp >= target.max_hp:
            return f"{prefix}HP 已满，没有效果。"
        self._spend_ability_cost(actor, action, int(entry["cost"]))
        dice_result = roll(entry["heal_dice"], self.rng)
        amount = max(0, dice_result.total + modifier)
        actual = target.heal(amount)
        return (
            f"{prefix}{entry['heal_dice']}={dice_result.total} + "
            f"{entry['attribute']}调整 {modifier:+d} = {amount}，"
            f"实际恢复 {actual} 点 HP。"
        )

    def _use_damage(
        self, actor: Any, target: Any, entry: dict, label: str,
        modifier: int, action: str,
    ) -> str:
        """伤害类：校验目标 → 扣费 → d20 命中 → 伤害骰，任一步失败都不掷骰。"""
        if getattr(target, "down", False):
            raise CombatError(f"{target.name} 已倒地，不能成为攻击目标。")
        self._spend_ability_cost(actor, action, int(entry["cost"]))
        target_ac = self._ability_target_ac(target)
        outcome = resolve_attack(
            modifier,
            entry["damage_dice"],
            modifier,
            target_ac,
            self.rng,
        )
        if outcome.hit and outcome.damage is not None:
            if hasattr(target, "take_damage"):
                target.take_damage(outcome.damage.total)
            else:
                target.hp = max(0, target.hp - outcome.damage.total)
        return self._format_ability_damage(
            actor, target, entry, label, modifier, outcome
        )

    @staticmethod
    def _ability_target_ac(target: Any) -> int:
        """玩家直接用派生 AC；敌人（EnemyState）按名字查模板。"""
        ac = getattr(target, "ac", None)
        if ac is not None:
            return int(ac)
        return int(get_enemy_template(target.name)["ac"])

    @staticmethod
    def _format_ability_damage(
        actor: Any, target: Any, entry: dict, label: str, modifier: int,
        outcome: AttackOutcome,
    ) -> str:
        attack = outcome.attack
        prefix = f"{actor.name} 使用{label} {entry['name']} 攻击 {target.name}："
        attr = entry["attribute"]
        if attack.is_fumble:
            return f"{prefix}d20=1，失手，必定未命中（AC {attack.target_ac}）。"
        if not attack.hit:
            return (
                f"{prefix}d20={attack.natural} + {attr}调整 {modifier:+d} = "
                f"{attack.total}，未命中 AC {attack.target_ac}。"
            )
        damage = outcome.damage
        if damage is None:
            return f"{prefix}命中 AC {attack.target_ac}。"
        if attack.is_critical:
            return (
                f"{prefix}自然 20，暴击，命中 AC {attack.target_ac}；"
                f"伤害骰 {entry['damage_dice']} 取满值 + {attr}调整 "
                f"{modifier:+d} = {damage.total} 点伤害。"
            )
        return (
            f"{prefix}d20={attack.natural} + {attr}调整 {modifier:+d} = "
            f"{attack.total}，命中 AC {attack.target_ac}；"
            f"伤害 {entry['damage_dice']}={damage.dice.total} + {modifier:+d} = "
            f"{damage.total} 点伤害。"
        )
