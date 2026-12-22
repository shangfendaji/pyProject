"""combat 模块：命中、暴击、伤害及 CombatResolver。"""

import random

import pytest

from game import config
from game.character import PlayerCharacter
from game.combat import (
    AttackOutcome,
    AttackRoll,
    CombatError,
    CombatResolver,
    DamageRoll,
    resolve_attack,
    roll_attack,
    roll_damage,
)
from game.dice import RollResult
from game.session import EnemyState
from tests._helpers import ScriptedRng


def make_warrior(name="战士甲", seat=1):
    return PlayerCharacter(name, "战士", seat, weapon="长剑")


def make_enemy(name="杂兵"):
    stats = config.ENEMIES[name]
    return EnemyState(
        name=name, hp=stats["hp"], max_hp=stats["hp"], boss=bool(stats.get("boss", False))
    )


@pytest.mark.parametrize(
    ("natural", "bonus", "ac", "hit"),
    [
        (20, -10, 99, True),   # 自然 20 必命中
        (1, 99, 1, False),     # 自然 1 必失手
        (12, 3, 15, True),     # 总值正好等于 AC
        (12, 3, 16, False),
        (10, 0, 10, True),
        (10, 0, 11, False),
        (15, -5, 10, True),
    ],
)
def test_attack_roll_hit_rules(natural, bonus, ac, hit):
    attack = AttackRoll(natural, bonus, ac)

    assert attack.total == natural + bonus
    assert attack.is_critical is (natural == 20)
    assert attack.is_fumble is (natural == 1)
    assert attack.hit is hit


def test_attack_outcome_exposes_hit():
    outcome = AttackOutcome(AttackRoll(10, 3, 13), None)

    assert outcome.hit is True


def test_roll_attack_draws_one_d20_and_keeps_modifiers():
    rng = ScriptedRng([14])

    attack = roll_attack(2, 15, rng)

    assert attack == AttackRoll(natural=14, attack_bonus=2, target_ac=15)
    assert attack.hit is True
    assert rng.calls == [(1, 20)]


def test_normal_damage_adds_strength():
    damage = DamageRoll(RollResult(count=1, sides=6, values=(4,)), strength=3)

    assert damage.total == 7
    assert damage.dice.total == 4
    assert damage.strength == 3
    assert damage.critical is False


def test_damage_total_is_never_negative():
    assert DamageRoll(RollResult(1, 4, (1,)), strength=-5).total == 0
    assert DamageRoll(RollResult(1, 4, (1,)), strength=-1).total == 0


def test_roll_damage_normal_uses_one_die_per_count_and_adds_strength():
    rng = ScriptedRng([2, 5])

    damage = roll_damage("2d6", 1, rng=rng)

    assert damage.dice == RollResult(2, 6, (2, 5))
    assert damage.total == 8
    assert damage.critical is False
    assert rng.calls == [(1, 6), (1, 6)]


def test_roll_damage_critical_takes_maximum_and_no_rng_draw():
    rng = ScriptedRng([])

    damage = roll_damage("2d6", 3, critical=True, rng=rng)

    assert damage.dice == RollResult(2, 6, (6, 6))
    assert damage.total == 15
    assert damage.critical is True
    assert rng.calls == []


def test_roll_damage_default_random_source_produces_valid_dice():
    damage = roll_damage("1d6", 0, rng=random.Random(2026))

    assert damage.dice.count == 1 and damage.dice.sides == 6
    assert 1 <= damage.total <= 6


def test_resolve_attack_normal_hit_draws_d20_then_damage():
    rng = ScriptedRng([10, 4])

    outcome = resolve_attack(2, "1d6", 3, 12, rng)

    assert outcome.hit is True
    assert outcome.attack == AttackRoll(10, 2, 12)
    assert outcome.damage == DamageRoll(RollResult(1, 6, (4,)), 3)
    assert outcome.damage.total == 7
    assert rng.calls == [(1, 20), (1, 6)]


def test_resolve_attack_miss_does_not_roll_damage():
    rng = ScriptedRng([2])

    outcome = resolve_attack(2, "1d6", 3, 15, rng)

    assert outcome.hit is False
    assert outcome.attack.total == 4
    assert outcome.damage is None
    assert rng.calls == [(1, 20)]


def test_resolve_attack_fumble_always_misses_regardless_of_bonus():
    rng = ScriptedRng([1])

    outcome = resolve_attack(99, "1d6", 3, 1, rng)

    assert outcome.attack.is_fumble is True
    assert outcome.hit is False
    assert outcome.damage is None
    assert rng.calls == [(1, 20)]


def test_resolve_attack_critical_always_hits_and_maximizes_damage():
    rng = ScriptedRng([20])

    outcome = resolve_attack(-99, "2d6", 1, 999, rng)

    assert outcome.attack.is_critical is True
    assert outcome.hit is True
    assert outcome.damage.dice == RollResult(2, 6, (6, 6))
    assert outcome.damage.total == 13
    assert outcome.damage.critical is True
    assert rng.calls == [(1, 20)]


def test_combat_error_is_a_value_error():
    assert issubclass(CombatError, ValueError)


def test_resolver_player_attack_hit_damages_enemy_with_strength():
    rng = ScriptedRng([10, 4])
    resolver = CombatResolver(rng)
    player = make_warrior()
    enemy = make_enemy()  # AC 10, HP 8

    result = resolver.resolve("attack", player, enemy)

    assert result["log"] and isinstance(result["log"][0], str)
    assert "命中" in result["log"][0] and "7" in result["log"][0]
    assert enemy.hp == 1
    assert rng.calls == [(1, 20), (1, 6)]


def test_attack_log_labels_strength_only_on_damage():
    """命中修正与伤害加值来源不同：力量不能被标成「命中修正」。"""
    rng = ScriptedRng([10, 4])
    resolver = CombatResolver(rng)

    line = resolver.resolve("attack", make_warrior(), make_enemy())["log"][0]

    assert "命中修正 +4" in line    # 战士命中修正
    assert "（力量 +3）" in line    # 伤害加值来自力量


def test_resolver_player_attack_critical_uses_max_damage():
    rng = ScriptedRng([20])
    resolver = CombatResolver(rng)
    player = make_warrior()
    enemy = make_enemy()  # HP 8; critical 1d6 max 6 + strength 3 = 9

    result = resolver.resolve("attack", player, enemy)

    assert enemy.hp == 0 and enemy.down is True
    assert "暴击" in result["log"][0] and "9" in result["log"][0]
    assert rng.calls == [(1, 20)]
    assert rng.values == []


def test_resolver_player_attack_fumble_leaves_enemy_untouched():
    rng = ScriptedRng([1])
    resolver = CombatResolver(rng)
    enemy = make_enemy()

    result = resolver.resolve("attack", make_warrior(), enemy)

    assert enemy.hp == 8
    assert "失手" in result["log"][0]
    assert "未命中" in result["log"][0]
    assert rng.calls == [(1, 20)]


def test_resolver_player_attack_normal_miss_leaves_enemy_untouched():
    rng = ScriptedRng([2])  # 2 + 战士命中修正 4 = 6 < 杂兵 AC 10
    resolver = CombatResolver(rng)
    enemy = make_enemy()

    result = resolver.resolve("attack", make_warrior(), enemy)

    assert enemy.hp == 8
    assert "未命中" in result["log"][0]
    assert "6" in result["log"][0] and "10" in result["log"][0]
    assert rng.calls == [(1, 20)]


def test_resolver_player_attack_never_drops_enemy_hp_below_zero():
    rng = ScriptedRng([15, 4])
    resolver = CombatResolver(rng)
    enemy = EnemyState(name="杂兵", hp=3, max_hp=8)

    result = resolver.resolve("attack", make_warrior(), enemy)

    assert enemy.hp == 0
    assert enemy.max_hp == 8
    assert enemy.down is True
    assert "7" in result["log"][0]


def test_resolver_player_attack_uses_unarmed_damage_dice():
    rng = ScriptedRng([12, 2])
    resolver = CombatResolver(rng)
    player = PlayerCharacter("游侠甲", "游侠", 1)  # hit_bonus 0, damage 1d4 + strength 0
    enemy = make_enemy()

    result = resolver.resolve("attack", player, enemy)

    assert player.damage_dice == "1d4"
    assert enemy.hp == 6
    assert "2" in result["log"][0]
    assert rng.calls == [(1, 20), (1, 4)]


def test_resolver_rejects_downed_attacker_without_rolling():
    rng = ScriptedRng([])
    player = make_warrior()
    player.take_damage(999)
    enemy = make_enemy()

    with pytest.raises(CombatError, match="不能攻击"):
        CombatResolver(rng).resolve("attack", player, enemy)

    assert enemy.hp == 8
    assert rng.calls == []


def test_resolver_rejects_downed_enemy_as_target_without_rolling():
    rng = ScriptedRng([])
    enemy = EnemyState(name="杂兵", hp=0, max_hp=8)

    with pytest.raises(CombatError, match="不能成为攻击目标"):
        CombatResolver(rng).resolve("attack", make_warrior(), enemy)

    assert rng.calls == []


def test_enemy_turn_uses_ai_target_and_damage_dice():
    rng = ScriptedRng([10, 3, 4])
    resolver = CombatResolver(rng)
    healthy = make_warrior()  # HP 28
    wounded = PlayerCharacter("游侠乙", "游侠", 2, hp=5)  # AC 13, HP 5
    boss = make_enemy("Boss")  # attack +4, 2d6

    result = resolver.resolve("enemy_turn", boss, [healthy, wounded])

    assert result["log"] and isinstance(result["log"][0], str)
    assert "游侠乙" in result["log"][0] and "7" in result["log"][0]
    assert wounded.hp == 0 and wounded.down is True
    assert healthy.hp == 28 and healthy.down is False
    assert rng.calls == [(1, 20), (1, 6), (1, 6)]


def test_enemy_turn_fumble_never_damages_player():
    rng = ScriptedRng([1])
    resolver = CombatResolver(rng)
    player = make_warrior()
    boss = make_enemy("Boss")

    result = resolver.resolve("enemy_turn", boss, [player])

    assert player.hp == 28 and player.down is False
    assert "失手" in result["log"][0]
    assert rng.calls == [(1, 20)]


def test_enemy_turn_miss_does_not_roll_damage():
    rng = ScriptedRng([9])  # 杂兵攻击 +1，总值 10 < 战士 AC 11
    resolver = CombatResolver(rng)
    player = make_warrior()
    enemy = make_enemy()

    result = resolver.resolve("enemy_turn", enemy, [player])

    assert player.hp == 28
    assert "未命中" in result["log"][0]
    assert rng.calls == [(1, 20)]


def test_enemy_turn_with_no_alive_targets_does_not_roll():
    rng = ScriptedRng([])
    player = make_warrior()
    player.take_damage(999)
    enemy = make_enemy()

    result = CombatResolver(rng).resolve("enemy_turn", enemy, [player])

    assert len(result["log"]) == 1 and "没有可攻击的存活玩家" in result["log"][0]
    assert player.hp == 0 and player.down is True
    assert rng.calls == []


def test_enemy_turn_skips_down_players_even_if_their_hp_is_lower():
    rng = ScriptedRng([1])
    downed = make_warrior("战士甲", 1)
    downed.take_damage(999)
    alive = PlayerCharacter("游侠甲", "游侠", 2)

    result = CombatResolver(rng).resolve("enemy_turn", make_enemy(), [downed, alive])

    assert "游侠甲" in result["log"][0]
    assert downed.hp == 0
    assert alive.hp == 24 and alive.down is False
    assert rng.calls == [(1, 20)]


def test_enemy_turn_rejects_downed_enemy_without_rolling():
    rng = ScriptedRng([])
    enemy = EnemyState(name="杂兵", hp=0, max_hp=8)

    with pytest.raises(CombatError, match="不能行动"):
        CombatResolver(rng).resolve("enemy_turn", enemy, [make_warrior()])

    assert rng.calls == []


def test_heal_rolls_d6_adds_strength_and_restores_hp():
    rng = ScriptedRng([5])
    player = make_warrior()
    player.take_damage(10)  # 28 -> 18
    resolver = CombatResolver(rng)

    result = resolver.resolve("heal", player, player)

    assert player.hp == 26
    assert "实际恢复 8 点 HP" in result["log"][0]
    assert rng.calls == [(1, 6)]


def test_heal_is_capped_at_max_hp_and_reports_actual_amount():
    rng = ScriptedRng([6])
    player = make_warrior()
    player.take_damage(4)  # 28 -> 24; 1d6=6 + strength 3 = 9，实际只能恢复 4
    resolver = CombatResolver(rng)

    result = resolver.resolve("heal", player, player)

    assert player.hp == player.max_hp == 28
    assert "实际恢复 4 点 HP" in result["log"][0]
    assert rng.calls == [(1, 6)]


def test_heal_rejects_full_hp_target_without_rolling():
    """满血目标属无效施放：抛 CombatError，状态机据此不消耗行动点。"""
    rng = ScriptedRng([])
    player = make_warrior()
    resolver = CombatResolver(rng)

    with pytest.raises(CombatError, match="HP 已满"):
        resolver.resolve("heal", player, player)

    assert player.hp == 28
    assert rng.calls == []


def test_heal_rejects_downed_target_without_rolling():
    """倒地目标要用复活而不是治疗，同样抛 CombatError。"""
    rng = ScriptedRng([])
    player = make_warrior()
    player.take_damage(999)
    resolver = CombatResolver(rng)

    with pytest.raises(CombatError, match="无法治疗"):
        resolver.resolve("heal", player, player)

    assert player.hp == 0 and player.down is True
    assert rng.calls == []


def test_heal_amount_is_clamped_to_zero_for_negative_strength():
    rng = ScriptedRng([2])
    player = make_warrior()
    player.take_damage(1)  # 28 -> 27
    player.strength = -5
    resolver = CombatResolver(rng)

    result = resolver.resolve("heal", player, player)

    assert player.hp == 27
    assert "实际恢复 0 点 HP" in result["log"][0]
    assert rng.calls == [(1, 6)]


def test_revive_restores_half_max_hp_without_rolling():
    rng = ScriptedRng([])
    medic = PlayerCharacter("医师乙", "医师", 2)
    fighter = make_warrior()
    fighter.take_damage(999)
    resolver = CombatResolver(rng)

    result = resolver.resolve("revive", medic, fighter)

    assert fighter.hp == 14 and fighter.down is False
    assert "复活" in result["log"][0] and "14" in result["log"][0]
    assert rng.calls == []


def test_revive_rounds_half_max_hp_up_for_odd_max_hp():
    rng = ScriptedRng([])
    player = make_warrior()
    player.max_hp = 15
    player.take_damage(999)

    result = CombatResolver(rng).resolve("revive", player, player)

    assert player.hp == 8 and player.down is False
    assert "8" in result["log"][0] and "15" in result["log"][0]
    assert rng.calls == []


def test_revive_does_not_affect_a_standing_target():
    rng = ScriptedRng([])
    player = make_warrior()

    result = CombatResolver(rng).resolve("revive", player, player)

    assert player.hp == 28 and player.down is False
    assert "未倒地" in result["log"][0]
    assert rng.calls == []


def test_resolver_rejects_unknown_action_without_rolling():
    rng = ScriptedRng([])
    resolver = CombatResolver(rng)

    with pytest.raises(CombatError, match="未知战斗动作"):
        resolver.resolve("dance", make_warrior(), make_enemy())

    assert rng.calls == []


def test_resolver_keeps_and_reuses_injected_rng():
    rng = ScriptedRng([10, 4])
    resolver = CombatResolver(rng)

    assert resolver.rng is rng
    enemy = make_enemy()
    resolver.resolve("attack", make_warrior(), enemy)
    assert enemy.hp == 1


def test_resolver_without_rng_can_still_resolve_with_valid_results():
    enemy = make_enemy("Boss")
    player = make_warrior()
    resolver = CombatResolver()

    assert resolver.rng is not None
    result = resolver.resolve("attack", player, enemy)

    assert isinstance(result["log"][0], str)
    assert 0 <= enemy.hp <= enemy.max_hp
