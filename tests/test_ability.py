"""v1.4 体力/魔力与技能法术结算测试。

覆盖 spec 验收标准 1-3：
1. 回合开始恢复体力（力量//4+1）与魔力（1），不超上限；
2. 体力/魔力不足时拒绝且不掷骰不生效；
3. 火焰箭（伤害类法术）走 d20 命中 → 1d6 + 智力调整。
"""

import pytest

from game import config
from game.board import Cell
from game.character import PlayerCharacter
from game.combat import CombatError, CombatResolver
from game.event import EventResult
from game.session import EnemyState, GameSession, SessionError
from tests._helpers import FixedRng


def make_cells():
    return {(x, y): Cell() for x in range(3) for y in range(3)}


def warrior(seat=1, **kwargs):
    """战士：力量16 敏捷12 体质12 智力5 感知8 魅力10。

    派生 max_hp=28、attack=3、AC=11、max_stamina=22、max_mana=13。
    """
    return PlayerCharacter("丁铭", "战士", seat, **kwargs)


def mage(seat=3, **kwargs):
    """法师：力量10 敏捷12 体质8 智力16 感知12 魅力5。

    派生 max_hp=14、attack=0、AC=11、max_stamina=12、max_mana=34。
    """
    return PlayerCharacter("谢诗祺", "法师", seat, **kwargs)


def make_enemy(name="杂兵", hp=8):
    return EnemyState(name=name, hp=hp, max_hp=hp)


# ---------------------------------------------------------------------------
# 验收标准 1：回合开始恢复体力 / 魔力
# ---------------------------------------------------------------------------


class TestTurnResourceRegen:
    def test_stamina_and_mana_restored_at_turn_start(self):
        p = warrior()
        p.stamina = 0
        p.mana = 0
        game = GameSession(
            chapter_id="c", cells=make_cells(), players=[p]
        )
        # 力量16 → 16//4+1 = 5；魔力固定 +1
        assert game.players[0].stamina == 5
        assert game.players[0].mana == 1

    def test_regen_capped_at_maximum(self):
        p = warrior()
        p.stamina = p.max_stamina - 1
        p.mana = p.max_mana
        GameSession(chapter_id="c", cells=make_cells(), players=[p])
        assert p.stamina == p.max_stamina  # 只补 1 点，不越上限
        assert p.mana == p.max_mana

    def test_each_player_restores_on_own_turn(self):
        p1 = warrior(seat=1)
        p2 = mage(seat=2)
        p1.stamina = 0
        p2.stamina = 0
        game = GameSession(
            chapter_id="c", cells=make_cells(), players=[p1, p2]
        )
        assert p1.stamina == 5           # seat 1 先手：恢复 力量16//4+1
        assert p2.stamina == 0           # seat 2 尚未到自己的回合
        game.step({"type": "end_turn"})  # 轮到 seat 2
        assert p2.stamina == 3           # 法师 力量10//4+1

    def test_regen_amount_follows_strength(self):
        """恢复量由属性驱动：战士力量16→5，法师力量10→3；魔力固定 1。"""
        w = warrior()
        w.stamina = 0
        w.mana = 0
        m = mage(seat=2)
        m.stamina = 0
        m.mana = 0
        game = GameSession(chapter_id="c", cells=make_cells(), players=[w, m])
        assert w.stamina == 5          # 16//4+1
        assert w.mana == 1
        game.step({"type": "end_turn"})
        assert m.stamina == 3          # 10//4+1
        assert m.mana == 1

    def test_entering_combat_does_not_restore_again(self):
        """进战斗是同一回合的延续，不能再触发一次资源恢复。"""
        cells = make_cells()
        cells[(0, 0)] = Cell(event_id="ambush")
        p = warrior()
        game = GameSession(
            chapter_id="chapter1", cells=cells, players=[p],
            event_engine=_CombatStub(), resolver=CombatResolver(rng=FixedRng()),
        )
        p.stamina = 3   # 模拟本回合已消耗
        p.mana = 2

        game.step({"type": "action", "action": "investigate"})

        assert game.phase == "战斗阶段"
        assert p.stamina == 3   # 若误调 _start_turn 会变成 8
        assert p.mana == 2

    def test_combat_victory_does_not_restore_again(self):
        """战斗胜利回探索时只重置移动力，不重复恢复资源。"""
        game, player = _combat_session(rng_values=(18, 6))  # 18 命中、1d8=6
        player.stamina = 3

        game.step({"type": "action", "action": "skill",
                   "skill_id": "power_strike", "target": 0})

        assert game.phase == "探索阶段"
        assert player.stamina == 0   # 3 - 消耗3；若重复恢复会回 5


# ---------------------------------------------------------------------------
# 验收标准 2：资源不足拒绝且不掷骰不生效
# ---------------------------------------------------------------------------


class TestResourceExhaustion:
    def test_spell_without_mana_raises_and_changes_nothing(self):
        caster = mage()
        caster.mana = 0
        enemy = make_enemy()
        resolver = CombatResolver(rng=FixedRng())  # 空脚本：多掷一次即失败

        with pytest.raises(CombatError, match="魔力不足"):
            resolver.resolve("spell", caster, enemy, "fire_bolt")

        assert enemy.hp == 8      # 未造成伤害
        assert caster.mana == 0   # 未扣减

    def test_skill_without_stamina_raises_and_changes_nothing(self):
        actor = warrior()
        actor.stamina = 1
        enemy = make_enemy()
        resolver = CombatResolver(rng=FixedRng())

        with pytest.raises(CombatError, match="体力不足"):
            resolver.resolve("skill", actor, enemy, "power_strike")

        assert actor.stamina == 1
        assert enemy.hp == 8

    def test_sufficient_resource_is_spent(self):
        actor = warrior()
        enemy = make_enemy()
        resolver = CombatResolver(rng=FixedRng(10, 5))  # d20=10 命中, 1d8=5
        resolver.resolve("skill", actor, enemy, "power_strike")
        assert actor.stamina == 22 - 3   # 强力打击消耗 3

    def test_role_cannot_use_another_roles_spell(self):
        actor = warrior()
        enemy = make_enemy()
        resolver = CombatResolver(rng=FixedRng())
        with pytest.raises(CombatError, match="不能使用"):
            resolver.resolve("spell", actor, enemy, "fire_bolt")

    def test_unknown_ability_id(self):
        actor = warrior()
        enemy = make_enemy()
        resolver = CombatResolver(rng=FixedRng())
        with pytest.raises(CombatError, match="未知技能"):
            resolver.resolve("skill", actor, enemy, "no_such_skill")


# ---------------------------------------------------------------------------
# 验收标准 3：伤害类 d20 命中 → 伤害骰 + 属性调整
# ---------------------------------------------------------------------------


class TestAbilityDamage:
    def test_fire_bolt_hits_with_intelligence_modifier(self):
        caster = mage()
        enemy = make_enemy()          # AC 10
        rng = FixedRng(15, 4)         # d20=15, 1d6=4
        resolver = CombatResolver(rng=rng)

        detail = resolver.resolve("spell", caster, enemy, "fire_bolt")

        # 智力16 → 调整 +3：15+3=18 ≥ AC10 命中；伤害 4+3=7
        assert enemy.hp == 1
        assert caster.mana == 34 - 2
        assert "火焰箭" in detail["log"][0]
        assert rng.values == []       # 恰好用掉两枚骰

    def test_miss_does_not_roll_damage(self):
        caster = mage()
        enemy = make_enemy("Boss", hp=40)   # AC 15
        rng = FixedRng(1)                   # 自然 1 → 必失手
        resolver = CombatResolver(rng=rng)

        resolver.resolve("spell", caster, enemy, "fire_bolt")

        assert enemy.hp == 40
        assert rng.values == []             # 未掷伤害骰

    def test_natural_20_is_critical_full_damage(self):
        caster = mage()
        enemy = make_enemy()
        resolver = CombatResolver(rng=FixedRng(20))
        resolver.resolve("spell", caster, enemy, "fire_bolt")
        # 暴击取满值 1d6=6，+智力3 = 9
        assert enemy.hp == 0


class TestAbilityHeal:
    def test_bandage_heals_ally_with_perception_modifier(self):
        healer = warrior()
        target = warrior(seat=2)
        target.hp = 10
        rng = FixedRng(3)               # 1d4=3
        resolver = CombatResolver(rng=rng)

        detail = resolver.resolve("skill", healer, target, "bandage")

        # 战士感知8 → 调整 -1：3-1=2
        assert target.hp == 12
        assert healer.stamina == 22 - 2
        assert "包扎" in detail["log"][0]

    def test_self_target_heal(self):
        actor = warrior()
        actor.hp = 10
        resolver = CombatResolver(rng=FixedRng(5))  # 1d6=5
        resolver.resolve("skill", actor, actor, "second_wind")
        # 体质12 → 调整 +1：5+1=6
        assert actor.hp == 16

    def test_heal_skill_on_enemy_raises(self):
        """治疗类技能打敌人属误用，应报 CombatError 而不是 AttributeError。"""
        actor = warrior()
        enemy = make_enemy()
        resolver = CombatResolver(rng=FixedRng())
        with pytest.raises(CombatError, match="不是可治疗"):
            resolver.resolve("skill", actor, enemy, "bandage")

    def test_heal_skill_on_full_hp_target_raises_and_costs_nothing(self):
        """目标满血属于无效施放：抛 CombatError，既不掷骰也不消耗体力。"""
        actor = warrior()
        actor.hp = actor.max_hp
        resolver = CombatResolver(rng=FixedRng())   # 不应掷骰
        with pytest.raises(CombatError, match="HP 已满"):
            resolver.resolve("skill", actor, actor, "second_wind")
        assert actor.stamina == 22

    def test_heal_skill_on_downed_target_raises(self):
        """倒地队友要复活而不是治疗，报错文案需指向复活。"""
        actor = warrior()
        target = warrior(seat=2)
        target.take_damage(999)
        resolver = CombatResolver(rng=FixedRng())
        with pytest.raises(CombatError, match="需要先复活"):
            resolver.resolve("skill", actor, target, "bandage")
        assert actor.stamina == 22

    def test_heal_target_is_validated_before_range(self):
        """满血队友即使在射程外，也报「HP 已满」而不是「射程」——先判目标再判射程。"""
        cells = {(x, y): Cell() for x in range(6) for y in range(3)}
        healer = warrior()
        healer.x, healer.y = 0, 0
        target = warrior(seat=2)
        target.x, target.y = 5, 0        # 远超包扎射程 1，且满血
        resolver = CombatResolver(rng=FixedRng())
        resolver.bind_cells(cells)

        with pytest.raises(CombatError, match="HP 已满"):
            resolver.resolve("skill", healer, target, "bandage")


# ---------------------------------------------------------------------------
# 状态机接入：action == "skill" / "spell"
# ---------------------------------------------------------------------------


class _CombatStub:
    """只产出一次战斗事件的事件引擎替身。"""

    events = {}

    def __init__(self, enemy_names=("杂兵",)):
        self.enemy_names = list(enemy_names)

    def run(self, event_id, *, trigger=None, party=None, consumed=None):
        return EventResult(
            event_id=event_id,
            title="伏击",
            kind="combat",
            spawn_request={"enemies": list(self.enemy_names)},
        )


def _combat_session(enemy_names=("杂兵",), player=None, rng_values=(12, 4)):
    """构造一个已进入战斗、seat 1 战士行动的会话。"""
    cells = make_cells()
    cells[(0, 0)] = Cell(event_id="ambush")
    player = player or warrior()
    game = GameSession(
        chapter_id="chapter1",
        cells=cells,
        players=[player],
        event_engine=_CombatStub(enemy_names),
        resolver=CombatResolver(rng=FixedRng(*rng_values)),
    )
    game.step({"type": "action", "action": "investigate"})
    assert game.phase == "战斗阶段"
    return game, player


class TestSessionAbilityActions:
    def test_skill_in_combat_spends_stamina_and_marks_acted(self):
        game, player = _combat_session()
        enemy = game.enemies[0]
        hp_before = enemy.hp

        game.step({"type": "action", "action": "skill",
                   "skill_id": "power_strike", "target": 0})

        assert player.stamina == 22 - 3
        assert enemy.hp < hp_before
        assert game.acted is True

    def test_spell_in_combat_spends_mana(self):
        caster = mage(seat=1)
        game, _ = _combat_session(player=caster, rng_values=(18, 6))
        game.step({"type": "action", "action": "spell",
                   "spell_id": "fire_bolt", "target": 0})
        assert caster.mana == 34 - 2

    def test_damage_skill_rejected_in_explore_phase(self):
        p = warrior()
        game = GameSession(
            chapter_id="c", cells=make_cells(), players=[p],
            resolver=CombatResolver(rng=FixedRng()),
        )
        with pytest.raises(SessionError, match="探索阶段"):
            game.step({"type": "action", "action": "skill",
                       "skill_id": "power_strike", "target": 0})

    def test_explore_phase_allows_self_heal_skill(self):
        p = warrior()
        p.hp = 10
        game = GameSession(
            chapter_id="c", cells=make_cells(), players=[p],
            resolver=CombatResolver(rng=FixedRng(4)),
        )
        game.step({"type": "action", "action": "skill", "skill_id": "second_wind"})
        assert p.hp == 10 + 4 + 1   # 1d6=4 + 体质调整 1

    def test_damage_log_has_no_double_sign(self):
        """伤害公式里已经带「+」的连接符，调整值不应再重复正号。"""
        actor = warrior()
        enemy = make_enemy()
        resolver = CombatResolver(rng=FixedRng(10, 5))

        detail = resolver.resolve("skill", actor, enemy, "power_strike")

        line = detail["log"][0]
        assert "+ +" not in line
        assert "1d8=5（力量调整 +3）" in line   # 5 + 力量调整 3
        assert "共造成 8 点伤害" in line

    def test_heal_spell_uses_mana(self):
        """治疗类法术走魔力而非体力。"""
        healer = PlayerCharacter("谢诗祺", "医师", 2)
        target = warrior(seat=1)
        target.hp = 10
        resolver = CombatResolver(rng=FixedRng(5))   # 1d8=5

        resolver.resolve("spell", healer, target, "cure_wounds")

        cost = config.ability_entry("spell", "cure_wounds")["cost"]
        assert target.hp > 10
        assert healer.mana == healer.max_mana - cost   # 治疗术按数据表消耗魔力
        assert healer.stamina == healer.max_stamina    # 体力不动

    def test_downed_target_is_reported_before_range(self):
        """伤害类与治疗类一致：先判目标（已倒地）再判射程。"""
        cells = {(x, y): Cell() for x in range(6) for y in range(3)}
        actor = warrior()
        actor.x, actor.y = 0, 0
        enemy = make_enemy(hp=0)
        enemy.x, enemy.y = 5, 0        # 远超强力打击射程 1，且已倒地
        resolver = CombatResolver(rng=FixedRng())
        resolver.bind_cells(cells)

        with pytest.raises(CombatError, match="已倒地"):
            resolver.resolve("skill", actor, enemy, "power_strike")

        assert actor.stamina == 22

    def test_out_of_range_skill_spends_nothing(self):
        """射程/视线不通过时既不扣资源也不掷骰。"""
        cells = {(x, y): Cell() for x in range(6) for y in range(3)}
        actor = warrior()
        actor.x, actor.y = 0, 0
        enemy = make_enemy()
        enemy.x, enemy.y = 5, 0        # 远超强力打击射程 1
        resolver = CombatResolver(rng=FixedRng())
        resolver.bind_cells(cells)

        with pytest.raises(CombatError, match="射程"):
            resolver.resolve("skill", actor, enemy, "power_strike")

        assert actor.stamina == 22
        assert enemy.hp == 8

    def test_damage_skill_without_target_raises_clear_error(self):
        game, _player = _combat_session()
        with pytest.raises(SessionError, match="需要指定目标敌人"):
            game.step({"type": "action", "action": "skill",
                       "skill_id": "power_strike"})

    def test_heal_skill_requires_target_seat(self):
        p = warrior()
        game = GameSession(
            chapter_id="c", cells=make_cells(), players=[p],
            resolver=CombatResolver(rng=FixedRng()),
        )
        with pytest.raises(SessionError, match="目标队友"):
            game.step({"type": "action", "action": "skill", "skill_id": "bandage"})

    def test_insufficient_resource_becomes_session_error(self):
        p = warrior()
        game = GameSession(
            chapter_id="c", cells=make_cells(), players=[p],
            resolver=CombatResolver(rng=FixedRng()),
        )
        p.hp = 10       # 非满血，否则治疗会先被「HP 已满」拦下
        p.stamina = 0   # 构造时已恢复过一次，这里手动清零
        with pytest.raises(SessionError, match="体力不足"):
            game.step({"type": "action", "action": "skill",
                       "skill_id": "second_wind"})

    def test_invalid_heal_does_not_consume_the_action(self):
        """无效治疗（满血队友）抛 SessionError，不换人、不标记已行动。"""
        p1 = warrior(seat=1)
        p2 = warrior(seat=2)
        game = GameSession(
            chapter_id="c", cells=make_cells(), players=[p1, p2],
            resolver=CombatResolver(rng=FixedRng()),
        )

        with pytest.raises(SessionError, match="HP 已满"):
            game.step({"type": "action", "action": "heal", "target": 2})

        assert game.current_seat == 1     # 回合没有因为无效操作被消耗
        assert game.acted is False

    def test_invalid_ability_heal_does_not_mark_acted(self):
        """战斗阶段的无效技能治疗同样不算行动，玩家还能继续攻击。"""
        game, player = _combat_session()
        player.hp = player.max_hp        # 自身满血

        with pytest.raises(SessionError, match="HP 已满"):
            game.step({"type": "action", "action": "skill",
                       "skill_id": "second_wind"})

        assert game.acted is False
        assert player.stamina == 22      # 未扣体力
