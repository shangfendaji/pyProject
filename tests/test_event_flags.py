"""EventEngine flag_gated / flag_set 测试。

覆盖：
  - gated 满足 / 不满足 → 返回值
  - 顶层 flag_set 产出
  - check 分支级 flag_set 合并
  - 无 flag 字段事件行为不变
  - EventEngine 只读外部 flags（不修改传入 set）
  - 多 flag_gated AND 逻辑
  - once 优先于 gated（顺序验证）
"""

from __future__ import annotations

import json
import tempfile
import random
from pathlib import Path

import pytest

from game.event import EventEngine, EventResult
from game.character import PlayerCharacter


def _make_engine(events_dict: dict) -> EventEngine:
    """用临时目录写一个最小 chapter JSON，返回 EventEngine。"""
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        chapter_json = tmp_path / "chapterX.json"
        chapter_json.write_text(
            json.dumps({"chapter": "chapterX", "events": events_dict}, ensure_ascii=False),
            encoding="utf-8",
        )
        return EventEngine("chapterX", events_dir=tmp_path)


def _trigger(name: str = "甲") -> PlayerCharacter:
    return PlayerCharacter(name, "战士", 1)


def _party() -> list[PlayerCharacter]:
    return [PlayerCharacter("甲", "战士", 1), PlayerCharacter("乙", "游侠", 2)]


# ============================================================
# 1. flag_gated 前置条件
# ============================================================

def test_gated_not_met_returns_none():
    engine = _make_engine({
        "E_GATED": {
            "title": "需要前置", "kind": "reward", "once": False,
            "flag_gated": "X_UNLOCKED",
            "effect": {"heal": 10},
        }
    })
    # flags 没有 X_UNLOCKED → 返回 None
    result = engine.run("E_GATED", trigger=_trigger(), flags=set())
    assert result is None


def test_gated_met_returns_result():
    engine = _make_engine({
        "E_GATED": {
            "title": "需要前置", "kind": "reward", "once": False,
            "flag_gated": "X_UNLOCKED",
            "effect": {"heal": 10},
        }
    })
    result = engine.run("E_GATED", trigger=_trigger(), flags={"X_UNLOCKED"})
    assert result is not None
    assert result.kind == "reward"


def test_gated_multiple_all_required():
    engine = _make_engine({
        "E_G": {
            "title": "多前置", "kind": "reward", "once": False,
            "flag_gated": ["A", "B"],
            "effect": {"heal": 5},
        }
    })
    # 只有 A → 不满足
    assert engine.run("E_G", trigger=_trigger(), flags={"A"}) is None
    # A+B → 满足
    assert engine.run("E_G", trigger=_trigger(), flags={"A", "B"}) is not None


def test_gated_none_flags_when_gated_declared_returns_none():
    """事件声明了 flag_gated 但调用时 flags=None → 视为不满足。"""
    engine = _make_engine({
        "E_G": {
            "title": "有gated", "kind": "reward", "once": False,
            "flag_gated": "X", "effect": {"heal": 5},
        }
    })
    assert engine.run("E_G", trigger=_trigger(), flags=None) is None


def test_no_gated_always_runs_even_without_flags():
    """没有声明 flag_gated 的事件，不传 flags 也能跑。"""
    engine = _make_engine({
        "E_FREE": {
            "title": "无前置", "kind": "reward", "once": False,
            "effect": {"heal": 5},
        }
    })
    assert engine.run("E_FREE", trigger=_trigger(), flags=None) is not None
    assert engine.run("E_FREE", trigger=_trigger(), flags=set()) is not None


# ============================================================
# 2. 顶层 flag_set 产出
# ============================================================

def test_top_level_flag_set_single():
    engine = _make_engine({
        "E_001": {
            "title": "打标单", "kind": "reward", "once": False,
            "flag_set": "E_001_done",
            "effect": {"heal": 3},
        }
    })
    result = engine.run("E_001", trigger=_trigger(), flags=set())
    assert result.flags_set == ["E_001_done"]


def test_top_level_flag_set_multiple():
    engine = _make_engine({
        "E_001": {
            "title": "打标多", "kind": "combat", "once": False,
            "flag_set": ["A", "B", "C"],
            "effect": {"spawn": ["杂兵"]},
        }
    })
    result = engine.run("E_001", flags=set())
    assert sorted(result.flags_set) == ["A", "B", "C"]


def test_top_level_flag_set_all_event_kinds_support():
    """四类事件都支持顶层 flag_set。"""
    events = {
        "E_C": {"title": "c", "kind": "combat", "once": False, "flag_set": "C_d",
                "effect": {"spawn": ["杂兵"]}},
        "E_R": {"title": "r", "kind": "reward", "once": False, "flag_set": "R_d",
                "effect": {"heal": 1}},
        "E_T": {"title": "t", "kind": "trap", "once": False, "flag_set": "T_d",
                "effect": {"damage": 1}},
        "E_CH": {"title": "ch", "kind": "check", "once": False, "flag_set": "CH_d",
                 "dc": 1, "attribute": "attack",
                 "on_success": {"message": "ok"}},
    }
    engine = _make_engine(events)
    trigger = _trigger()
    party = _party()
    assert engine.run("E_C", flags=set()).flags_set == ["C_d"]
    assert engine.run("E_R", trigger=trigger, flags=set()).flags_set == ["R_d"]
    assert engine.run("E_T", trigger=trigger, flags=set()).flags_set == ["T_d"]
    assert engine.run("E_CH", trigger=trigger, party=party, flags=set()).flags_set == ["CH_d"]


# ============================================================
# 3. check 分支级 flag_set
# ============================================================

def test_check_success_branch_flag_set_merged():
    engine = _make_engine({
        "E_CHK": {
            "title": "石碑", "kind": "check", "once": False,
            "dc": 1, "attribute": "attack",  # 几乎必然成功
            "flag_set": "top",
            "on_success": {"message": "ok", "flag_set": "ok"},
            "on_failure": {"message": "fail", "flag_set": "fail"},
        }
    })
    result = engine.run("E_CHK", trigger=_trigger(), flags=set())
    assert "top" in result.flags_set
    assert "ok" in result.flags_set
    assert "fail" not in result.flags_set
    assert sorted(result.flags_set) == ["ok", "top"]


def test_check_failure_branch_flag_set_merged():
    rng = random.Random(99)
    engine = _make_engine({
        "E_CHK": {
            "title": "石碑", "kind": "check", "once": False,
            "dc": 30, "attribute": "attack",  # 几乎必然失败
            "flag_set": "top",
            "on_success": {"message": "ok", "flag_set": "ok"},
            "on_failure": {"message": "fail", "flag_set": "fail"},
        }
    })
    engine.rng = rng
    result = engine.run("E_CHK", trigger=_trigger(), flags=set())
    assert "top" in result.flags_set
    assert "fail" in result.flags_set
    assert "ok" not in result.flags_set


# ============================================================
# 4. EventEngine 只读外部 flags
# ============================================================

def test_engine_does_not_mutate_external_flags():
    engine = _make_engine({
        "E_001": {
            "title": "打标", "kind": "reward", "once": False,
            "flag_gated": "X",
            "flag_set": "E_done",
            "effect": {"heal": 3},
        }
    })
    external_flags = {"X"}
    engine.run("E_001", trigger=_trigger(), flags=external_flags)
    # 外部集合不应被 EventEngine 修改
    assert external_flags == {"X"}


def test_engine_reads_flags_only_gate_logic():
    """EventEngine 只读外部 flags 做 gated 判断，不写入。"""
    engine = _make_engine({
        "E_g": {"title": "g", "kind": "reward", "once": False,
                "flag_gated": "unlock", "effect": {"heal": 2}},
    })
    external = {"unlock"}
    result = engine.run("E_g", trigger=_trigger(), flags=external)
    assert result is not None
    assert external == {"unlock"}  # 未被修改


# ============================================================
# 5. once 优先于 gated
# ============================================================

def test_once_consumed_returns_none_before_gate_check():
    """once 已消耗 → 返回 None（即使 gated 满足）。"""
    engine = _make_engine({
        "E_ONCE": {
            "title": "一次", "kind": "reward", "once": True,
            "flag_gated": "X",
            "effect": {"heal": 5},
        }
    })
    consumed = {"E_ONCE"}
    # 虽然 gated 满足，但 once 已消耗
    assert engine.run("E_ONCE", trigger=_trigger(),
                       consumed=consumed, flags={"X"}) is None


# ============================================================
# 6. 无 flag 字段的事件行为不变（回归）
# ============================================================

def test_no_flag_fields_event_behavior_unchanged():
    """不传 flag_gated / flag_set 的事件，行为与改动前一致。"""
    engine = _make_engine({
        "E_OLD": {
            "title": "旧式", "kind": "reward", "once": True,
            "effect": {"target": "all", "heal": 4},
        }
    })
    party = _party()
    consumed: set[str] = set()
    # 不传 flags 参数 → 正常执行
    result = engine.run("E_OLD", trigger=_trigger(),
                       party=party, consumed=consumed)
    assert result is not None
    assert result.flags_set == []
    assert result.consumed is True
    # HP 恢复正常
    assert all(p.hp == p.max_hp for p in party)
    assert "E_OLD" in consumed


def test_no_flag_fields_event_consumed_twice():
    engine = _make_engine({
        "E_OLD": {
            "title": "旧式", "kind": "reward", "once": True,
            "effect": {"heal": 4},
        }
    })
    consumed = {"E_OLD"}
    assert engine.run("E_OLD", trigger=_trigger(), consumed=consumed) is None
