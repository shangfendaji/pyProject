"""tests/test_event_spawn.py

v1.1 spawn_request 扩展测试：
  - spawn 每项支持 "敌种名" 或 {"name":..., "position":[x,y]} 两种形态
  - event.py 仅做 position 结构校验（2 个整数列表）
  - 越界/阻挡由消费侧摆放逻辑结算
"""
from __future__ import annotations

import pytest

from game.event import EventEngine, EventResult
from game.character import PlayerCharacter


@pytest.fixture(scope="module")
def engine() -> EventEngine:
    return EventEngine("chapter1")


@pytest.fixture()
def warrior() -> PlayerCharacter:
    return PlayerCharacter(name="测试", role="战士", seat=1, x=0, y=0)


# ------- 验收点 1 & 2: Boss 带坐标 / 普通事件兼容 -------

class TestSpawnRequestShapes:
    """v1.1 spawn_request 两种形态并存。"""

    def test_boss_spawn_preserves_position(self, engine, warrior):
        """E_BOSS 的 Boss 是 dict + position，杂兵仍是 str。"""
        r = engine.run("E_BOSS", trigger=warrior, party=[warrior])
        assert r is not None
        enemies = r.spawn_request["enemies"]
        assert len(enemies) == 2
        boss, grunt = enemies
        assert boss == {"name": "Boss", "position": [12, 9]}
        assert grunt == "杂兵"

    def test_combat_event_plain_strings_unchanged(self, engine, warrior):
        """E_003（林中伏兵）还是纯 string 列表。"""
        r = engine.run("E_003", trigger=warrior, party=[warrior])
        assert r is not None
        enemies = r.spawn_request["enemies"]
        assert enemies == ["杂兵", "杂兵", "射手"]

    def test_non_combat_events_have_empty_spawn(self, engine, warrior):
        """奖励/陷阱事件 spawn_request 为空列表，不受扩展影响。"""
        for eid in ("E_001", "E_002", "E_006"):
            r = engine.run(eid, trigger=warrior, party=[warrior])
            assert r is not None, f"{eid} 不应返回 None"
            assert r.spawn_request["enemies"] == []


# ------- 验收点 3: 非法 position 由 event.py 报错 -------

class TestSpawnValidation:
    """非法 spawn 结构：event.py 即时报错，而非静默接受。"""

    def test_position_not_list_rejected(self):
        with pytest.raises(ValueError):
            EventEngine._normalize_spawn(
                [{"name": "Boss", "position": "12,10"}]
            )

    def test_position_wrong_length_rejected(self):
        with pytest.raises(ValueError):
            EventEngine._normalize_spawn(
                [{"name": "Boss", "position": [1, 2, 3]}]
            )

    def test_position_not_integer_rejected(self):
        with pytest.raises(TypeError):
            EventEngine._normalize_spawn(
                [{"name": "Boss", "position": [12, "10"]}]
            )

    def test_position_bool_treated_as_non_integer(self):
        # bool 是 int 子类，但游戏坐标不应是 True/False
        with pytest.raises(TypeError):
            EventEngine._normalize_spawn(
                [{"name": "Boss", "position": [True, 0]}]
            )

    def test_position_float_rejected(self):
        with pytest.raises(TypeError):
            EventEngine._normalize_spawn(
                [{"name": "Boss", "position": [12.0, 10]}]
            )

    def test_dict_missing_name_rejected(self):
        with pytest.raises(ValueError):
            EventEngine._normalize_spawn([{"position": [1, 2]}])

    def test_dict_empty_name_rejected(self):
        with pytest.raises(ValueError):
            EventEngine._normalize_spawn(
                [{"name": "", "position": [1, 2]}]
            )

    def test_unknown_item_type_rejected(self):
        with pytest.raises(TypeError):
            EventEngine._normalize_spawn([42])

    def test_empty_string_name_rejected(self):
        with pytest.raises(ValueError):
            EventEngine._normalize_spawn([""])

    def test_position_can_be_negative(self):
        """负数坐标 event.py 接受，越界由消费侧结算。"""
        normalized = EventEngine._normalize_spawn(
            [{"name": "Boss", "position": [-1, -1]}]
        )
        assert normalized == [{"name": "Boss", "position": [-1, -1]}]

    def test_position_can_be_tuple(self):
        """tuple 也可，消费侧 list/tuple 都能处理。"""
        normalized = EventEngine._normalize_spawn(
            [{"name": "Boss", "position": (5, 7)}]
        )
        assert normalized == [{"name": "Boss", "position": (5, 7)}]

    def test_dict_without_position_is_ok(self):
        """普通敌人 dict 不带 position 也可（由螺旋定位）。"""
        normalized = EventEngine._normalize_spawn(
            [{"name": "杂兵"}]
        )
        assert normalized == [{"name": "杂兵"}]

    def test_mixed_list_valid(self):
        """Boss 带坐标 + 普通敌种纯 string 混合。"""
        normalized = EventEngine._normalize_spawn(
            [
                {"name": "Boss", "position": [12, 10]},
                "杂兵",
                "射手",
                {"name": "精英", "position": [8, 8]},
            ]
        )
        assert normalized == [
            {"name": "Boss", "position": [12, 10]},
            "杂兵",
            "射手",
            {"name": "精英", "position": [8, 8]},
        ]


# ------- 验收点 4: 越界/阻挡不在 event.py 校验 -------

class TestOutOfScopeValidation:
    """event.py 不碰 board，越界/阻挡由摆放逻辑判定。"""

    def test_oob_position_accepted_by_event_engine(self):
        """event.py 只验类型，不验地图边界。"""
        r = EventResult(
            event_id="TEST",
            title="T",
            kind="combat",
            spawn_request={
                "enemies": [{"name": "Boss", "position": [999, 999]}]
            },
        )
        assert r.spawn_request["enemies"][0]["position"] == [999, 999]


# ------- 回归：旧有角色 / 事件不受影响 -------

class TestRegression:
    def test_all_chapter1_events_run(self, engine, warrior):
        """chapter1 所有事件 run() 不抛异常。"""
        all_ids = [
            "E_001", "E_002", "E_003", "E_004", "E_005",
            "E_006", "E_BOSS",
        ]
        for eid in all_ids:
            r = engine.run(eid, trigger=warrior, party=[warrior])
            assert r is not None, f"{eid} 返回 None"
            assert isinstance(r.spawn_request, dict)
            assert "enemies" in r.spawn_request


# ------- 消费侧（#49）兼容回归 -------
# shangfendaji 最终复核后补：event 层的输出必须能被 #49 的 _parse_spawn_entry 消费。

class TestDownstreamCompatibility:
    """event.py 输出 → #49 session._enter_combat（dict 兼容）不会崩的最小回归测试。"""

    def test_non_list_spawn_rejected(self, engine):
        """_normalize_spawn 对非 list 入参抛 TypeError，不把字符串逐字符迭代。"""
        # 这些在修复前会静默迭代 → 现在都应该 TypeError
        for bad in ["Boss", {"name": "Boss"}, 42, None, ("Boss",)]:
            with pytest.raises(TypeError):
                EventEngine._normalize_spawn(bad)  # type: ignore[arg-type]

    def test_normalized_list_passthrough(self, engine):
        """list 入参正常返回（不抛错）。"""
        assert EventEngine._normalize_spawn(["Boss", "杂兵"]) == ["Boss", "杂兵"]
        assert EventEngine._normalize_spawn([
            {"name": "Boss", "position": [5, 5]}, "杂兵",
        ]) == [{"name": "Boss", "position": [5, 5]}, "杂兵"]

    def test_e_boss_spawn_have_boss_dict_plus_minions_str(self, engine, warrior):
        """E_BOSS 的 spawn 是 Boss dict + 杂兵 string，混合形态。"""
        r = engine.run("E_BOSS", trigger=warrior, party=[warrior])
        enemies = r.spawn_request["enemies"]
        assert len(enemies) == 2
        # 第一项 Boss —— dict 带 position
        boss = enemies[0]
        assert isinstance(boss, dict)
        assert boss.get("name") == "Boss"
        assert "position" in boss
        # 第二项杂兵 —— 纯 string
        minion = enemies[1]
        assert isinstance(minion, str)
        assert minion == "杂兵"

    def test_dict_spawn_items_are_parseable_by_49_contract(self, engine, warrior):
        """模拟 #49 的 _parse_spawn_entry 逻辑处理本 PR 输出 —— 不应崩。"""
        r = engine.run("E_BOSS", trigger=warrior, party=[warrior])
        names = []
        for entry in r.spawn_request["enemies"]:
            if isinstance(entry, str):
                names.append(entry)
            elif isinstance(entry, dict):
                names.append(entry.get("name"))
            else:
                raise TypeError(f"非预期 spawn 项类型: {type(entry)}")
        assert names == ["Boss", "杂兵"]
