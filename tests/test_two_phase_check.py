"""v1.4 两段式 check 事件测试。

覆盖 spec 验收标准 4：check 事件触发后不立即掷骰，触发者发「确定」才掷；
自然 20 大成功效果翻倍、自然 1 大失败惩罚翻倍，且都无视修正。
使用真实 EventEngine 读取 data/events/chapter1.json 的 E_004 石碑事件。
"""

import pytest

from game.board import Cell
from game.character import PlayerCharacter
from game.event import EventEngine, EventResult
from game.session import GameSession, SessionError
from tests._helpers import FixedRng

CHECK_EVENT_ID = "E_004"   # 古老石碑：dc 12，成功 +6 HP，失败 -2 HP


def make_cells():
    cells = {(x, y): Cell() for x in range(3) for y in range(3)}
    cells[(0, 0)] = Cell(event_id=CHECK_EVENT_ID)
    return cells


def make_player(seat=1):
    """战士：attack=3，用于检定修正。"""
    return PlayerCharacter("丁铭", "战士", seat)


def make_session(*rng_values, players=None):
    rng = FixedRng(*rng_values)
    engine = EventEngine("chapter1", rng=rng)
    game = GameSession(
        chapter_id="chapter1",
        cells=make_cells(),
        players=players or [make_player()],
        event_engine=engine,
    )
    return game, engine, rng


# ---------------------------------------------------------------------------
# 第一段：触发但不掷骰
# ---------------------------------------------------------------------------


class TestPhaseOne:
    def test_investigate_check_enters_pending_without_rolling(self):
        game, engine, rng = make_session(20)
        player = game.players[0]

        snapshot = game.step({"type": "action", "action": "investigate"})

        assert game.pending_check is not None
        assert game.pending_check["event_id"] == CHECK_EVENT_ID
        assert game.pending_check["trigger_seat"] == player.seat
        assert rng.calls == []                       # 尚未掷骰
        assert CHECK_EVENT_ID not in game.consumed_events
        assert snapshot["pending_check"]["event_id"] == CHECK_EVENT_ID
        assert any("等待" in line for line in snapshot["log"])

    def test_pending_blocks_other_intents(self):
        game, _engine, _rng = make_session(20)
        game.step({"type": "action", "action": "investigate"})

        with pytest.raises(SessionError, match="等待确认"):
            game.step({"type": "move", "path": [(1, 0)]})

    def test_end_turn_cancels_pending_without_rolling(self):
        """放弃检定：不掷骰、不标记消耗，防止客户端无确认入口时卡死。"""
        game, _engine, rng = make_session(20)
        game.step({"type": "action", "action": "investigate"})

        snapshot = game.step({"type": "end_turn"})

        assert game.pending_check is None
        assert rng.calls == []
        assert CHECK_EVENT_ID not in game.consumed_events
        assert any("放弃" in line for line in snapshot["log"])

    def test_pending_check_exposes_title_and_description(self):
        game, _engine, _rng = make_session(20)
        snapshot = game.step({"type": "action", "action": "investigate"})
        pending = snapshot["pending_check"]
        assert pending["title"] == "古老石碑"
        assert pending["description"]   # 非空，供弹窗层展示


# ---------------------------------------------------------------------------
# 第二段：确认后掷骰
# ---------------------------------------------------------------------------


class TestPhaseTwo:
    def test_confirm_rolls_and_consumes(self):
        game, _engine, rng = make_session(15)   # 15+3=18 ≥ dc12 成功
        player = game.players[0]
        player.hp = 10
        game.step({"type": "action", "action": "investigate"})

        game.step({"type": "action", "action": "confirm_check"})

        assert len(rng.calls) == 1
        assert game.pending_check is None
        assert CHECK_EVENT_ID in game.consumed_events
        assert player.hp == 16                  # 成功分支 +6

    def test_non_trigger_cannot_confirm(self):
        p1 = make_player(seat=1)
        p2 = make_player(seat=2)
        p2.name = "谢诗祺"
        game, _engine, rng = make_session(15, players=[p1, p2])
        game.step({"type": "action", "action": "investigate"})
        # 人为把 pending 的触发者改成别人，模拟非触发者尝试确认
        game.pending_check["trigger_seat"] = p2.seat

        with pytest.raises(SessionError, match="只有触发者"):
            game.step({"type": "action", "action": "confirm_check"})
        assert rng.calls == []                   # 掷骰仍未发生

    def test_confirm_without_pending_raises(self):
        game, _engine, _rng = make_session()
        with pytest.raises(SessionError, match="没有等待确认"):
            game.step({"type": "action", "action": "confirm_check"})

    def test_result_reports_natural_and_critical(self):
        game, _engine, _rng = make_session(20)
        game.step({"type": "action", "action": "investigate"})
        snapshot = game.step({"type": "action", "action": "confirm_check"})
        assert any("大成功" in line for line in snapshot["log"])


# ---------------------------------------------------------------------------
# 大成功 / 大失败
# ---------------------------------------------------------------------------


class TestCritical:
    def test_natural_20_doubles_effect_and_ignores_modifier(self):
        game, _engine, _rng = make_session(20)
        player = game.players[0]
        player.hp = 10
        game.step({"type": "action", "action": "investigate"})
        game.step({"type": "action", "action": "confirm_check"})
        assert player.hp == 10 + 12              # 6 × 2，无视修正

    def test_natural_1_doubles_penalty_and_ignores_modifier(self):
        game, _engine, _rng = make_session(1)
        player = game.players[0]
        player.hp = 20
        game.step({"type": "action", "action": "investigate"})
        game.step({"type": "action", "action": "confirm_check"})
        assert player.hp == 20 - 4               # 2 × 2，无视修正

    def test_normal_roll_uses_modifier_without_doubling(self):
        game, _engine, _rng = make_session(5)    # 5+3=8 < 12 失败
        player = game.players[0]
        player.hp = 20
        game.step({"type": "action", "action": "investigate"})
        game.step({"type": "action", "action": "confirm_check"})
        assert player.hp == 20 - 2               # 未翻倍


# ---------------------------------------------------------------------------
# 事件引擎层直测
# ---------------------------------------------------------------------------


class TestEventEngineCheck:
    def test_is_check_detects_check_event(self):
        engine = EventEngine("chapter1")
        assert engine.is_check(CHECK_EVENT_ID) is True

    def test_run_returns_natural_and_critical_fields(self):
        engine = EventEngine("chapter1", rng=FixedRng(20))
        player = make_player()
        player.hp = 10
        result = engine.run(
            CHECK_EVENT_ID, trigger=player, party=[player], consumed=set()
        )
        assert result.natural == 20
        assert result.critical == "大成功"
        assert result.heal[player.seat] == 12

    def test_non_check_event_is_not_two_phase(self):
        engine = EventEngine("chapter1")
        assert engine.is_check("E_005") is False   # 宝箱是 reward 事件


# ---------------------------------------------------------------------------
# 日志可核对性
# ---------------------------------------------------------------------------


class TestCheckLog:
    def test_log_reports_roll_and_actual_amount(self):
        game, _engine, _rng = make_session(15)   # 15+3=18 ≥ 12 成功
        player = game.players[0]
        player.hp = 10
        game.step({"type": "action", "action": "investigate"})
        snapshot = game.step({"type": "action", "action": "confirm_check"})
        joined = "\n".join(snapshot["log"])
        assert "对抗 DC 12" in joined
        assert "实际恢复 6 点 HP" in joined

    def test_critical_log_hides_unscaled_message(self):
        """大成功时不再输出未翻倍的原文数值，避免与真实结算矛盾。"""
        game, _engine, _rng = make_session(20)
        player = game.players[0]
        player.hp = 10
        game.step({"type": "action", "action": "investigate"})
        snapshot = game.step({"type": "action", "action": "confirm_check"})
        joined = "\n".join(snapshot["log"])
        assert "恢复 6 HP" not in joined        # 原文的 6 不应出现
        assert "实际恢复 12 点 HP" in joined


# ---------------------------------------------------------------------------
# 第二段也需要落地 spawn；大成功对 target: all 同样翻倍
# ---------------------------------------------------------------------------


class _CheckWithSpawnStub:
    """两段式 check 事件，确认后返回 spawn_request。"""

    def is_check(self, event_id):
        return True

    def get(self, event_id):
        return {"title": "石像守卫", "kind": "check"}

    def run(self, event_id, *, trigger=None, party=None, consumed=None):
        return EventResult(
            event_id=event_id,
            title="石像守卫",
            kind="check",
            spawn_request={"enemies": ["杂兵"]},
            natural=15,
            dc=12,
            modifier=0,
        )


def test_confirm_check_can_start_combat():
    """check 事件配了 spawn 时，确认后同样要进入战斗阶段。"""
    cells = {(x, y): Cell() for x in range(3) for y in range(3)}
    cells[(0, 0)] = Cell(event_id="E_SPAWN")
    player = make_player()
    game = GameSession(
        chapter_id="chapter1",
        cells=cells,
        players=[player],
        event_engine=_CheckWithSpawnStub(),
    )

    game.step({"type": "action", "action": "investigate"})
    assert game.pending_check is not None

    game.step({"type": "action", "action": "confirm_check"})
    assert game.phase == "战斗阶段"
    assert len(game.enemies) == 1


def test_critical_doubles_effect_for_all_targets(tmp_path):
    """大成功翻倍要覆盖 target: all 分支，而不只是 self。"""
    import json
    data = {
        "name": "临时章节",
        "events": {
            "E_ALL": {
                "title": "全队祝福",
                "kind": "check",
                "dc": 12,
                "attribute": "attack",
                "on_success": {"target": "all", "heal": 3, "message": "全员恢复。"},
                "on_failure": {"target": "all", "damage": 1, "message": "全员受伤。"},
            }
        },
    }
    (tmp_path / "tmp_chapter.json").write_text(
        json.dumps(data, ensure_ascii=False), encoding="utf-8"
    )
    engine = EventEngine("tmp_chapter", events_dir=tmp_path, rng=FixedRng(20))
    p1 = make_player(seat=1)
    p2 = make_player(seat=2)
    p1.name = "甲"
    p2.name = "乙"

    result = engine.run("E_ALL", trigger=p1, party=[p1, p2], consumed=set())

    assert result.critical == "大成功"
    assert result.heal == {1: 6, 2: 6}   # 3 × 2，覆盖全队


def test_check_attribute_supports_v14_abilities(tmp_path):
    """v1.4 六大属性名作为检定属性时走 ability_mod，而不是恒为 0。"""
    import json

    data = {
        "name": "属性检定",
        "events": {
            "E_ATTR": {
                "title": "感知检定",
                "kind": "check",
                "dc": 10,
                "attribute": "感知",
                "on_success": {"target": "self", "heal": 2, "message": "通过。"},
                "on_failure": {"target": "self", "damage": 2, "message": "失败。"},
            }
        },
    }
    (tmp_path / "attr.json").write_text(
        json.dumps(data, ensure_ascii=False), encoding="utf-8"
    )
    engine = EventEngine("attr", events_dir=tmp_path, rng=FixedRng(12))
    player = make_player()   # 战士感知 8 → 调整 -1

    result = engine.run("E_ATTR", trigger=player, party=[player], consumed=set())

    assert result.modifier == -1     # 走 ability_mod，而不是回退成 0
    assert result.heal == {1: 2}     # 12 - 1 = 11 ≥ DC 10，成功


def test_check_without_attribute_uses_plain_d20(tmp_path):
    """未声明 attribute 时不加任何修正（纯 d20），不再回退到旧的 attack。"""
    import json

    data = {
        "name": "无属性检定",
        "events": {
            "E_PLAIN": {
                "title": "纯运气",
                "kind": "check",
                "dc": 10,
                "on_success": {"target": "self", "heal": 1},
                "on_failure": {"target": "self", "damage": 1},
            }
        },
    }
    (tmp_path / "plain.json").write_text(
        json.dumps(data, ensure_ascii=False), encoding="utf-8"
    )
    engine = EventEngine("plain", events_dir=tmp_path, rng=FixedRng(8))
    player = make_player()   # 战士命中修正 +4，旧默认会把 8 抬成 12

    result = engine.run("E_PLAIN", trigger=player, party=[player], consumed=set())

    assert result.modifier == 0
    assert result.damage == {1: 1}   # d20=8 < DC 10
    assert result.heal == {}


def test_check_zero_amount_branch_is_not_logged_as_zero(tmp_path):
    """分支数值为 0 时不应产生「实际恢复 0 点」这类噪音记录。"""
    import json

    data = {
        "name": "空效果",
        "events": {
            "E_ZERO": {
                "title": "无事发生",
                "kind": "check",
                "dc": 5,
                "attribute": "attack",
                "on_success": {"target": "self", "heal": 0, "message": "什么都没发生。"},
            }
        },
    }
    (tmp_path / "zero.json").write_text(
        json.dumps(data, ensure_ascii=False), encoding="utf-8"
    )
    engine = EventEngine("zero", events_dir=tmp_path, rng=FixedRng(15))
    player = make_player()

    result = engine.run("E_ZERO", trigger=player, party=[player], consumed=set())

    assert result.heal == {}
    assert result.heal_applied == {}


# ---------------------------------------------------------------------------
# 探索阶段全队倒地必须判负（否则 current_seat 置空、阶段仍探索 → 卡死）
# ---------------------------------------------------------------------------


def test_check_damage_that_downs_everyone_loses_the_game():
    """自然 1 双倍惩罚放倒全队时，回合收尾必须判负而不是卡死。"""
    game, _engine, _rng = make_session(1)   # 自然 1 → 伤害 2×2=4
    player = game.players[0]
    player.hp = 3

    game.step({"type": "action", "action": "investigate"})
    snapshot = game.step({"type": "action", "action": "confirm_check"})

    assert player.down is True
    assert snapshot["phase"] == "结束阶段"
    assert snapshot["outcome"] == "失败"
    assert game.current_seat is None
    assert any("全体玩家倒地" in line for line in snapshot["log"])


def test_all_target_check_skips_evacuated_players(tmp_path):
    """已撤离玩家完全退出对局：target: all 的伤害不应波及他们。"""
    import json

    data = {
        "name": "毒雾",
        "events": {
            "E_POISON": {
                "title": "毒雾",
                "kind": "check",
                "dc": 30,
                "attribute": "体质",
                "on_failure": {"target": "all", "damage": 5, "message": "毒雾扩散。"},
            }
        },
    }
    (tmp_path / "poison.json").write_text(
        json.dumps(data, ensure_ascii=False), encoding="utf-8"
    )
    cells = {(x, y): Cell() for x in range(3) for y in range(3)}
    cells[(0, 0)] = Cell(event_id="E_POISON")
    gone = make_player(seat=1)
    gone.name = "已撤离者"
    gone.evacuated = True
    gone.hp = 20
    here = make_player(seat=2)
    here.name = "在场者"
    here.hp = 20
    game = GameSession(
        chapter_id="poison",
        cells=cells,
        players=[gone, here],
        event_engine=EventEngine("poison", events_dir=tmp_path, rng=FixedRng(10)),
    )
    assert game.current_seat == 2   # 已撤离者不再轮到他

    game.step({"type": "action", "action": "investigate"})
    snapshot = game.step({"type": "action", "action": "confirm_check"})

    assert gone.hp == 20            # 已撤离者不受影响
    assert here.hp == 15            # 在场者承受 5 点
    assert not any("已撤离者" in line for line in snapshot["log"])


def test_all_target_check_wipes_party_and_loses(tmp_path):
    """target: all 的检定同样可以放倒全队，必须判负。"""
    import json

    data = {
        "name": "落石",
        "events": {
            "E_WIPE": {
                "title": "落石",
                "kind": "check",
                "dc": 30,
                "attribute": "敏捷",
                "on_failure": {"target": "all", "damage": 9, "message": "落石砸下。"},
            }
        },
    }
    (tmp_path / "wipe.json").write_text(
        json.dumps(data, ensure_ascii=False), encoding="utf-8"
    )
    cells = {(x, y): Cell() for x in range(3) for y in range(3)}
    cells[(0, 0)] = Cell(event_id="E_WIPE")
    p1 = make_player(seat=1)
    p2 = make_player(seat=2)
    p1.name, p2.name = "甲", "乙"
    p1.hp = p2.hp = 5
    game = GameSession(
        chapter_id="wipe",
        cells=cells,
        players=[p1, p2],
        event_engine=EventEngine("wipe", events_dir=tmp_path, rng=FixedRng(10)),
    )

    game.step({"type": "action", "action": "investigate"})
    snapshot = game.step({"type": "action", "action": "confirm_check"})

    assert p1.down and p2.down
    assert snapshot["phase"] == "结束阶段"
    assert snapshot["outcome"] == "失败"
