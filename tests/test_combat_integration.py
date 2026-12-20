"""战斗系统与 GameSession / main 的真实集成测试。"""

import random

from game.character import PlayerCharacter
from game.combat import CombatResolver
from game.event import EventResult
from game.main import build_local_session
from game.session import (
    PHASE_COMBAT,
    PHASE_EXPLORE,
    PHASE_OVER,
    Cell,
    GameSession,
    OUTCOME_WIN,
)


class ScriptedRng:
    """按给定序列返回 randint，并记录每次请求的范围。"""

    def __init__(self, values):
        self.values = list(values)
        self.calls = []

    def randint(self, a, b):
        self.calls.append((a, b))
        if not self.values:
            raise AssertionError(f"随机序列已耗尽，仍然请求 randint({a}, {b})")
        value = self.values.pop(0)
        assert a <= value <= b
        return value


class OneEncounterEngine:
    """只返回一次指定伏击的 EventEngine 替身，用于驱动真实战斗流程。"""

    def __init__(self, enemies):
        self.enemies = list(enemies)
        self.calls = []

    def run(self, event_id, *, trigger=None, party=None, consumed=None, flags=None):
        if consumed is not None and event_id in consumed:
            return None
        self.calls.append(event_id)
        if consumed is not None:
            consumed.add(event_id)
        return EventResult(
            event_id=event_id,
            title="伏击",
            kind="combat",
            message="遭遇伏击",
            spawn_request={"enemies": list(self.enemies)},
        )


def start_ambush(rng, enemies=("杂兵",)):
    player = PlayerCharacter("战士甲", "战士", 1, weapon="长剑")
    engine = OneEncounterEngine(enemies)
    cells = {(0, 0): Cell(event_id="ambush"), (1, 0): Cell()}
    session = GameSession(
        "chapter1",
        cells,
        [player],
        event_engine=engine,
        resolver=CombatResolver(rng),
        rng=rng,
    )
    opening = session.step({"type": "action", "action": "investigate"})
    return session, player, engine, opening


def test_real_session_attack_turns_enemy_ai_and_win_use_combat_resolver():
    rng = ScriptedRng([10, 4, 1, 10, 4])

    session, player, engine, opening = start_ambush(rng)

    assert opening["phase"] == PHASE_COMBAT
    assert opening["side"] == "玩家" and opening["current_seat"] == 1
    assert opening["enemies"] == [
        {
            "index": 0,
            "name": "杂兵",
            "hp": 8,
            "max_hp": 8,
            "boss": False,
            "down": False,
            "pos": [1, 0],
            "range": 1,
            "move_points": 3,
        }
    ]
    assert engine.calls == ["ambush"]
    assert isinstance(session.resolver, CombatResolver)
    assert session.resolver.rng is rng and session.rng is rng
    assert rng.calls == []  # 调查本身不消耗骰子

    # 第一轮：玩家 d20=10 + 命中修正 3 命中 AC 10，1d6=4 + 力量 3 造成 7，敌人剩 1。
    # 玩家 end_turn 后自动进入敌人回合，敌人 d20=1 自然失手，不掷伤害。
    first_attack = session.step({"type": "action", "action": "attack", "target": 0})
    first = session.step({"type": "end_turn"})
    first["log"] = first_attack["log"] + first["log"]

    assert session.phase == PHASE_COMBAT and session.outcome is None
    assert session.enemies[0].hp == 1 and session.enemies[0].down is False
    assert player.hp == 24 and player.down is False
    assert first["enemies"][0]["hp"] == 1 and first["enemies"][0]["down"] is False
    assert any("7" in line and "命中" in line for line in first["log"])
    assert any("失手" in line for line in first["log"])
    assert first["side"] == "玩家" and first["current_seat"] == 1
    assert rng.calls == [(1, 20), (1, 6), (1, 20)]

    # 第二轮：玩家再次命中并击杀；战斗立即胜利，不再给已倒地的敌人行动。
    second = session.step({"type": "action", "action": "attack", "target": 0})

    assert session.phase == PHASE_OVER and session.outcome == OUTCOME_WIN
    assert session.enemies[0].hp == 0 and session.enemies[0].down is True
    assert second["phase"] == PHASE_OVER and second["outcome"] == OUTCOME_WIN
    assert second["enemies"][0]["down"] is True
    assert second["current_seat"] is None and second["players"][0]["downed"] is False
    assert rng.calls == [(1, 20), (1, 6), (1, 20), (1, 20), (1, 6)]
    assert rng.values == []


def test_real_session_enemy_turn_can_critically_down_low_hp_player():
    rng = ScriptedRng([2, 20, 20])
    fighter = PlayerCharacter("战士甲", "战士", 1, weapon="长剑")
    ranger = PlayerCharacter("游侠乙", "游侠", 2, hp=3, x=1, y=1)  # AC 14, HP 3
    engine = OneEncounterEngine(["Boss"])
    cells = {(x, y): Cell() for x in range(2) for y in range(2)}
    cells[(0, 0)] = Cell(event_id="ambush")
    session = GameSession(
        "chapter1",
        cells,
        [fighter, ranger],
        event_engine=engine,
        resolver=CombatResolver(rng),
        rng=rng,
    )
    session.step({"type": "action", "action": "investigate"})

    # 战士 d20=2 + 3 = 5 < Boss AC 15：未命中，且不掷伤害骰。
    miss_attack = session.step({"type": "action", "action": "attack", "target": 0})
    miss = session.step({"type": "end_turn"})
    miss["log"] = miss_attack["log"] + miss["log"]
    assert session.enemies[0].hp == 40
    assert miss["current_seat"] == 2 and rng.calls == [(1, 20)]

    # 游侠自然 20 暴击命中；无武器 1d4 取满值 4 + 力量 1 = 5，Boss 剩 35。
    # 玩家 end_turn 后进入敌人回合，Boss 用 2d6 的暴击满值 12 按 AI 选择最少 HP 的游侠，游侠 HP 3 → 0 倒地。
    # Boss 的暴击不消耗伤害骰，因此随机源只消耗三枚 d20。
    result_attack = session.step({"type": "action", "action": "attack", "target": 0})
    result = session.step({"type": "end_turn"})
    result["log"] = result_attack["log"] + result["log"]

    assert rng.calls == [(1, 20), (1, 20), (1, 20)] and rng.values == []
    assert session.enemies[0].hp == 35 and session.enemies[0].down is False
    assert result["enemies"][0]["hp"] == 35
    assert ranger.hp == 0 and ranger.down is True
    assert result["players"][1]["hp"] == 0 and result["players"][1]["downed"] is True
    assert fighter.hp == 24 and result["players"][0]["downed"] is False
    assert session.phase == PHASE_COMBAT and session.current_seat == 1
    assert result["side"] == "玩家" and result["current_seat"] == 1
    joined_log = "\n".join(result["log"])
    assert "游侠乙" in joined_log and "Boss" in joined_log
    assert "暴击" in joined_log and "12" in joined_log


def test_session_heal_action_uses_real_resolver():
    rng = ScriptedRng([5])
    player = PlayerCharacter("战士甲", "战士", 1, weapon="长剑")
    player.take_damage(10)  # 24 -> 14
    session = GameSession(
        "chapter1",
        {(0, 0): Cell()},
        [player],
        resolver=CombatResolver(rng),
        rng=rng,
    )

    result = session.step({"type": "action", "action": "heal", "target": 1})

    assert player.hp == 22
    assert "实际恢复 8 点 HP" in result["log"][-1]
    assert rng.calls == [(1, 6)]
    assert session.phase == PHASE_EXPLORE and result["current_seat"] == 1


def test_session_revive_action_uses_real_resolver():
    rng = ScriptedRng([])
    fighter = PlayerCharacter("战士甲", "战士", 1)
    medic = PlayerCharacter("医师乙", "医师", 2)
    fighter.take_damage(999)
    session = GameSession(
        "chapter1",
        {(0, 0): Cell()},
        [fighter, medic],
        resolver=CombatResolver(rng),
        rng=rng,
    )

    assert session.current_seat == 2  # 跳过倒地的 1 号座位
    result = session.step({"type": "action", "action": "revive", "target": 1})

    assert fighter.hp == 12 and fighter.down is False
    assert "复活" in result["log"][-1] and "12" in result["log"][-1]
    assert rng.calls == []
    assert result["current_seat"] == 1


def test_build_local_session_uses_real_combat_resolver_and_removes_placeholder():
    import game.main as main

    rng = random.Random(7)
    session = build_local_session("chapter1", 2, rng=rng)

    assert isinstance(session.resolver, CombatResolver)
    assert session.resolver.rng is rng
    assert session.rng is rng
    assert not hasattr(main, "PlaceholderResolver")
