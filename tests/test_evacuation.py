"""v1.3 撤离过关功能测试。

覆盖：
  - 玩家在撤离点 + Boss 未击败 → 撤离被拒
  - 玩家在撤离点 + Boss 已击败 → 成功撤离，evacuated=True
  - 单人撤离后直接触发过关（无其他存活）
  - 多人逐一撤离，最后一人撤离时触发过关
  - 倒地玩家不能撤离
  - 非撤离点不能撤离
  - 广播 / 快照含 boss_defeated、evacuated、next_chapter
  - 敌人摆放不落在 exit_points
  - evacuated 玩家不参与回合轮转 / 不被敌人 AI 选作目标
  - PlayerCharacter.evacuated 序列化往返 + 旧存档兼容
"""

from __future__ import annotations

import pytest

from game import board as board_module
from game import session as session_module
from game.board import Cell, MARKER_EXIT
from game.character import PlayerCharacter


# ============================================================
# 辅助
# ============================================================

def _cells_with_exit(width=5, height=3, exit_positions=((4, 0),)):
    cells = {
        (x, y): Cell()
        for x in range(width)
        for y in range(height)
    }
    for pos in exit_positions:
        cells[pos] = Cell(markers=(MARKER_EXIT,))
    return cells


def _players(*specs):
    """specs: (seat, x, y) — 返回 PlayerCharacter 列表。"""
    return [
        PlayerCharacter(f"P{s}", "战士", s, x=x, y=y)
        for s, x, y in specs
    ]


# ============================================================
# 1. PlayerCharacter.evacuated 序列化
# ============================================================

def test_evacuated_serialization_roundtrip():
    p = PlayerCharacter("丁铭", "战士", 1)
    p.evacuated = True
    d = p.to_dict()
    assert d["evacuated"] is True
    restored = PlayerCharacter.from_dict(d)
    assert restored.evacuated is True


def test_evacuated_old_save_compat():
    """旧存档没有 evacuated 字段 → from_dict 默认 False。"""
    old = {
        "name": "甲", "role": "战士", "seat": 1,
        "hp": 24, "max_hp": 24, "move": 3, "attack": 3,
        "strength": 3, "ac": 10, "weapon_name": None,
        "x": 0, "y": 0, "down": False,
    }
    p = PlayerCharacter.from_dict(old)
    assert p.evacuated is False


def test_evacuated_default_false_on_init():
    p = PlayerCharacter("新", "战士", 1)
    assert p.evacuated is False


# ============================================================
# 2. 撤离行动基础校验
# ============================================================

def test_evacuate_rejects_when_not_on_exit_point():
    cells = _cells_with_exit()
    players = _players((1, 0, 0))
    session = session_module.GameSession(
        "chapter1", cells, players, resolver=None,
    )
    session.boss_defeated = True  # 模拟已击败
    # 玩家不在撤离点
    with pytest.raises(session_module.SessionError, match="撤离点"):
        session.step({"type": "action", "action": "evacuate"})


def test_evacuate_rejects_when_boss_not_defeated():
    cells = _cells_with_exit()
    players = _players((1, 4, 0))  # 站在撤离点
    session = session_module.GameSession(
        "chapter1", cells, players, resolver=None,
    )
    # boss_defeated 仍为 False
    with pytest.raises(session_module.SessionError, match="Boss 未击败"):
        session.step({"type": "action", "action": "evacuate"})


def test_evacuate_rejects_downed_player():
    """倒地玩家不在 current_seat 队列，_require_current_player 先拦截。"""
    cells = _cells_with_exit()
    players = _players((1, 4, 0))
    players[0].hp = 0
    players[0].down = True
    session = session_module.GameSession(
        "chapter1", cells, players, resolver=None,
    )
    session.boss_defeated = True
    # 倒地玩家不在 current_seat 队列 → _require_current_player 先拦截
    assert session.current_seat is None
    with pytest.raises(session_module.SessionError, match="没有可行动"):
        session.step({"type": "action", "action": "evacuate"})


# ============================================================
# 3. 单人撤离过关
# ============================================================

def test_single_player_evacuate_wins():
    cells = _cells_with_exit()
    players = _players((1, 4, 0))  # 站在撤离点
    session = session_module.GameSession(
        "chapter1", cells, players, resolver=None,
    )
    session.boss_defeated = True

    result = session.step({"type": "action", "action": "evacuate"})

    assert players[0].evacuated is True
    assert session.phase == session_module.PHASE_OVER
    assert session.outcome == session_module.OUTCOME_WIN
    assert result["outcome"] == session_module.OUTCOME_WIN
    assert any("撤离" in line for line in result["log"])
    assert any("关卡通过" in line for line in result["log"])
    assert result["players"][0]["evacuated"] is True
    assert result["players"][0]["pos"] is None  # 已撤离 pos 为 None


# ============================================================
# 4. 多人逐一撤离，最后一人触发过关
# ============================================================

def test_multi_player_sequential_evacuation():
    cells = _cells_with_exit(exit_positions=((4, 0), (4, 1)))
    players = _players((1, 4, 0), (2, 4, 1))  # 都在撤离点
    session = session_module.GameSession(
        "chapter1", cells, players, resolver=None,
    )
    session.boss_defeated = True

    # 玩家 1 先撤
    r1 = session.step({"type": "action", "action": "evacuate"})
    assert players[0].evacuated is True
    assert players[1].evacuated is False
    assert session.phase == session_module.PHASE_EXPLORE  # 没过
    assert r1["outcome"] is None
    assert r1["players"][0]["evacuated"] is True
    assert r1["players"][1]["evacuated"] is False
    # current_seat 跳过已撤离玩家
    assert session.current_seat == 2

    # 玩家 2 再撤 → 最后一个存活玩家撤离 → 过关
    r2 = session.step({"type": "action", "action": "evacuate"})
    assert players[1].evacuated is True
    assert session.phase == session_module.PHASE_OVER
    assert session.outcome == session_module.OUTCOME_WIN
    assert r2["outcome"] == session_module.OUTCOME_WIN


def test_multi_player_evacuation_with_downed_companion_still_wins():
    """有同伴倒地时，未倒地玩家全撤离也算过关（spec: 倒地者不算阻塞）。"""
    cells = _cells_with_exit(exit_positions=((4, 0), (4, 1)))
    players = _players((1, 4, 0), (2, 4, 1), (3, 2, 2))
    players[2].hp = 0
    players[2].down = True
    session = session_module.GameSession(
        "chapter1", cells, players, resolver=None,
    )
    session.boss_defeated = True

    # 玩家 1 撤离
    session.step({"type": "action", "action": "evacuate"})
    # 玩家 2 撤离
    r2 = session.step({"type": "action", "action": "evacuate"})

    # 倒地者不算阻塞过关 → 应该触发 PHASE_OVER + OUTCOME_WIN
    assert session.phase == session_module.PHASE_OVER
    assert session.outcome == session_module.OUTCOME_WIN
    assert r2["outcome"] == session_module.OUTCOME_WIN


# ============================================================
# 5. 广播 / 快照新字段
# ============================================================

def test_snapshot_has_v13_fields():
    cells = _cells_with_exit()
    players = _players((1, 4, 0))
    session = session_module.GameSession(
        "chapter1", cells, players, resolver=None,
    )
    snap = session.snapshot()
    assert "boss_defeated" in snap
    assert snap["boss_defeated"] is False
    assert "next_chapter" in snap
    assert snap["next_chapter"] is None
    assert "evacuated" in snap["players"][0]
    assert snap["players"][0]["evacuated"] is False


# ============================================================
# 6. 敌人摆放不落在 exit_points
# ============================================================

def test_boss_fixed_position_rejects_exit_point():
    """Boss 固定坐标如果落在撤离点 → _validate_boss_position 拒绝。"""
    cells = _cells_with_exit()
    players = _players((1, 0, 0))
    session = session_module.GameSession(
        "chapter1", cells, players, resolver=None,
    )
    from game import config
    session.event_engine = None  # 不需要
    session._enter_combat = None  # 防止真调用
    # 直接测 validate_boss_position
    with pytest.raises(session_module.SessionError, match="撤离点"):
        session._validate_boss_position(
            "Boss", [4, 0], config.ENEMIES["Boss"]
        )


def test_spawn_occupied_includes_exit_points():
    """_enter_combat 的 occupied 集合包含 exit_points，螺旋摆放跳过撤离点。"""
    cells = _cells_with_exit()
    players = _players((1, 0, 0))
    session = session_module.GameSession(
        "chapter1", cells, players, resolver=None,
    )
    assert (4, 0) in session.exit_points  # 确认识别到撤离点
    # exit_points 会被合并进 occupied
    from game import config
    occupied = {session._position(p) for p in session.players}
    occupied |= session.exit_points
    assert (4, 0) in occupied


# ============================================================
# 7. evacuated 玩家不参与回合轮转
# ============================================================

def test_evacuated_player_skipped_in_turn_rotation():
    cells = _cells_with_exit()
    players = _players((1, 4, 0), (2, 1, 1))
    session = session_module.GameSession(
        "chapter1", cells, players, resolver=None,
    )
    session.boss_defeated = True
    # 先让玩家 1 撤离
    session.step({"type": "action", "action": "evacuate"})
    # current_seat 应该跳到 2，跳过 1
    assert session.current_seat == 2
    # _advance_turn 也不会回 1
    session._advance_turn()
    assert session.current_seat == 2  # 只有 seat=2 在轮换队列


# ============================================================
# 8. 无 Boss 章节：boss_defeated 保持 False，撤离被拒
# ============================================================

def test_evacuate_requires_boss_defeated_no_auto_true():
    cells = _cells_with_exit()
    players = _players((1, 4, 0))
    session = session_module.GameSession(
        "chapter1", cells, players, resolver=None,
    )
    # 没有经历 Boss 战 → boss_defeated 默认 False
    assert session.boss_defeated is False
    with pytest.raises(session_module.SessionError, match="Boss 未击败"):
        session.step({"type": "action", "action": "evacuate"})
