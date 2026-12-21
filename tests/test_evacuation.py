"""v1.3 撤离过关功能测试。

覆盖：
  - evacuated 序列化往返、旧档缺省、默认 False
  - 撤离点 / Boss 未击败 / 倒地玩家 的撤离拒绝
  - 单人撤离与多人经同一撤离点逐一撤离
  - 倒地队友未复活时不过关；最后一名可行动玩家不得丢下队友独自撤离
  - 0 血队友被复活、全员撤离后才过关（含已撤离者的旧格不再占格）
  - 已撤离玩家不能被选作治疗 / 复活目标
  - 生成敌人跳过撤离点与已撤离玩家的旧坐标
  - 调查触发 Boss 战：杀 Boss 清场回探索，再走到撤离点过关
  - 无 Boss 的普通遭遇战清场不置 boss_defeated，仍不能撤离
  - 广播 / 快照含 boss_defeated、evacuated、next_chapter
  - Boss 章节扫描三态
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest

from game import session as session_module
from game.board import Cell, MARKER_EXIT
from game.character import PlayerCharacter
from game.event import EventEngine, EventResult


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
    """specs: (seat, x, y) — 返回未倒地的 PlayerCharacter 列表。"""
    return [
        PlayerCharacter(f"P{s}", "战士", s, x=x, y=y)
        for s, x, y in specs
    ]


def _knock_down(player):
    player.hp = 0
    player.down = True


class _RecordingResolver:
    """测试用最小结算器：记录调用，并根据 action 施加最小状态效果。"""

    def __init__(self):
        self.calls = []

    def resolve(self, action, actor, target):
        self.calls.append((action, actor, target))
        if action == "revive":
            target.revive()
        elif action == "attack":
            target.hp = 0
        elif action == "heal":
            target.heal(1)
        return {"log": [f"scripted {action}"]}


class _EventStub:
    """只提供状态机需要的事件接口：events 定义 + run 返回 spawn_request。"""

    def __init__(self, events, spawn_requests):
        self.events = events
        self._spawn_requests = spawn_requests
        self.calls = []

    def run(self, event_id, *, trigger=None, party=None, consumed=None):
        self.calls.append(event_id)
        if consumed is not None:
            if event_id in consumed:
                return None
            consumed.add(event_id)
        return EventResult(
            event_id=event_id,
            title=event_id,
            kind="combat",
            spawn_request={"enemies": list(self._spawn_requests[event_id])},
        )


def _enter_combat_session(resolver=None, boss_defeated=True):
    """单玩家站在 (4,0) 撤离点上的测试对局，默认已满足 Boss 条件。"""
    cells = _cells_with_exit(width=5, height=1, exit_positions=((4, 0),))
    players = _players((1, 4, 0))
    session = session_module.GameSession(
        "chapter1", cells, players, resolver=resolver,
    )
    session.boss_defeated = boss_defeated
    return session, players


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
    session = session_module.GameSession("chapter1", cells, players)
    session.boss_defeated = True
    with pytest.raises(session_module.SessionError, match="撤离点"):
        session.step({"type": "action", "action": "evacuate"})
    assert players[0].evacuated is False
    assert session.outcome is None


def test_evacuate_rejects_when_boss_not_defeated():
    session, players = _enter_combat_session(boss_defeated=False)
    with pytest.raises(session_module.SessionError, match="Boss 未击败"):
        session.step({"type": "action", "action": "evacuate"})
    assert players[0].evacuated is False
    assert session.current_seat == 1
    assert session.phase == session_module.PHASE_EXPLORE
    assert session.outcome is None


def test_evacuate_rejects_downed_player():
    """仅有一名倒地玩家时没有可行动者，入口先拦截。"""
    cells = _cells_with_exit()
    players = _players((1, 4, 0))
    _knock_down(players[0])
    session = session_module.GameSession("chapter1", cells, players)
    session.boss_defeated = True
    assert session.current_seat is None
    with pytest.raises(session_module.SessionError, match="没有可行动"):
        session.step({"type": "action", "action": "evacuate"})
    assert players[0].evacuated is False
    assert session.outcome is None


# ============================================================
# 3. 单人撤离过关
# ============================================================

def test_single_player_evacuate_wins():
    session, players = _enter_combat_session()
    result = session.step({"type": "action", "action": "evacuate"})

    assert players[0].evacuated is True
    assert session.phase == session_module.PHASE_OVER
    assert session.outcome == session_module.OUTCOME_WIN
    assert session.current_seat is None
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
    players = _players((1, 4, 0), (2, 4, 1))
    session = session_module.GameSession(
        "chapter1", cells, players, resolver=None,
    )
    session.boss_defeated = True

    r1 = session.step({"type": "action", "action": "evacuate"})
    assert players[0].evacuated is True
    assert players[1].evacuated is False
    assert session.phase == session_module.PHASE_EXPLORE
    assert r1["outcome"] is None
    assert r1["players"][0]["evacuated"] is True
    assert r1["players"][1]["evacuated"] is False
    assert session.current_seat == 2
    assert r1["current_seat"] == 2

    r2 = session.step({"type": "action", "action": "evacuate"})
    assert players[1].evacuated is True
    assert session.phase == session_module.PHASE_OVER
    assert session.outcome == session_module.OUTCOME_WIN
    assert r2["outcome"] == session_module.OUTCOME_WIN


def test_single_exit_accepts_second_player_after_first_evacuates():
    """已撤离者不再占格：同一单人撤离点可由下一位玩家走进并撤离。"""
    cells = _cells_with_exit(width=5, height=1, exit_positions=((4, 0),))
    players = _players((1, 4, 0), (2, 3, 0))
    session = session_module.GameSession("chapter1", cells, players)
    session.boss_defeated = True

    r1 = session.step({"type": "action", "action": "evacuate"})
    assert players[0].evacuated is True
    assert session.phase == session_module.PHASE_EXPLORE
    assert session.current_seat == 2
    assert r1["players"][0]["pos"] is None

    move = session.step({"type": "move", "path": [[4, 0]]})
    assert (players[1].x, players[1].y) == (4, 0)
    assert move["players"][1]["pos"] == [4, 0]
    assert move["players"][1]["move_points"] == players[1].move - 1

    r2 = session.step({"type": "action", "action": "evacuate"})
    assert players[1].evacuated is True
    assert session.phase == session_module.PHASE_OVER
    assert session.outcome == session_module.OUTCOME_WIN
    assert r2["outcome"] == session_module.OUTCOME_WIN
    assert all(p["pos"] is None for p in r2["players"])


# ============================================================
# 5. 倒地同伴阻塞过关；最后一名可行动者不得独自离开
# ============================================================

def test_last_active_cannot_evacuate_while_companion_is_down():
    cells = _cells_with_exit(width=5, height=1)
    players = _players((1, 4, 0), (2, 0, 0))
    _knock_down(players[1])
    session = session_module.GameSession("chapter1", cells, players)
    session.boss_defeated = True

    with pytest.raises(session_module.SessionError, match="仍有倒地队友未复活"):
        session.step({"type": "action", "action": "evacuate"})

    # 拒绝是原子的：不标记撤离、不结束、不换人、不误判倒地者为已撤离。
    assert players[0].evacuated is False
    assert players[1].evacuated is False
    assert players[1].down is True
    assert session.phase == session_module.PHASE_EXPLORE
    assert session.outcome is None
    assert session.current_seat == 1
    assert session.move_points[1] == players[0].move


def test_other_active_may_evacuate_but_last_active_is_stopped():
    cells = _cells_with_exit(width=5, height=1)
    players = _players((1, 4, 0), (2, 3, 0), (3, 0, 0))
    _knock_down(players[2])
    session = session_module.GameSession("chapter1", cells, players)
    session.boss_defeated = True

    # 还有第二名可行动者 → 允许 P1 先撤离；倒地 P3 仍未撤离，所以未过关。
    r1 = session.step({"type": "action", "action": "evacuate"})
    assert players[0].evacuated is True
    assert players[1].evacuated is False
    assert players[2].evacuated is False
    assert session.phase == session_module.PHASE_EXPLORE
    assert r1["outcome"] is None
    assert session.current_seat == 2

    # 后一位走进 P1 的旧撤离点（已撤离者不占格）。
    session.step({"type": "move", "path": [[4, 0]]})
    assert (players[1].x, players[1].y) == (4, 0)

    # P2 是最后一名可行动者：不能丢下倒地的 P3 独自撤离。
    with pytest.raises(session_module.SessionError, match="仍有倒地队友未复活"):
        session.step({"type": "action", "action": "evacuate"})
    assert players[1].evacuated is False
    assert players[2].down is True
    assert (players[1].x, players[1].y) == (4, 0)
    assert session.phase == session_module.PHASE_EXPLORE
    assert session.outcome is None
    assert session.current_seat == 2


def test_revive_downed_companion_then_all_players_evacuate():
    cells = _cells_with_exit(width=5, height=2)
    players = _players((1, 3, 1), (2, 2, 0))
    _knock_down(players[1])
    resolver = _RecordingResolver()
    session = session_module.GameSession(
        "chapter1", cells, players, resolver=resolver,
    )
    session.boss_defeated = True

    # P1 用复活行动救起 P2：回到半血以上，轮转交给 P2。
    revived = session.step({"type": "action", "action": "revive", "target": 2})
    assert [call[0] for call in resolver.calls] == ["revive"]
    assert resolver.calls[0][1] is players[0]
    assert resolver.calls[0][2] is players[1]
    assert players[1].down is False
    assert players[1].hp == (players[1].max_hp + 1) // 2
    assert revived["outcome"] is None
    assert session.current_seat == 2

    # P2 走进撤离点：此时 P1 仍在 (3,1)，路径 (3,0) 是空的。
    session.step({"type": "move", "path": [[3, 0], [4, 0]]})
    assert (players[1].x, players[1].y) == (4, 0)
    r2 = session.step({"type": "action", "action": "evacuate"})
    assert players[1].evacuated is True
    assert session.phase == session_module.PHASE_EXPLORE  # P1 尚未撤离
    assert r2["outcome"] is None
    assert session.current_seat == 1

    # P2 已撤离：其旧格 (4,0) 空出来，P1 也能走进同一撤离点。
    session.step({"type": "move", "path": [[4, 1], [4, 0]]})
    assert (players[0].x, players[0].y) == (4, 0)
    r1 = session.step({"type": "action", "action": "evacuate"})
    assert players[0].evacuated is True
    assert players[1].evacuated is True
    assert session.phase == session_module.PHASE_OVER
    assert session.outcome == session_module.OUTCOME_WIN
    assert r1["outcome"] == session_module.OUTCOME_WIN
    assert r1["boss_defeated"] is True
    assert r1["next_chapter"] is None
    assert all(p["pos"] is None and p["evacuated"] for p in r1["players"])
    # 只有那一次复活调用了正式 resolver；移动/撤离都由状态机处理。
    assert [call[0] for call in resolver.calls] == ["revive"]


def test_evacuated_player_cannot_be_target_of_heal_or_revive():
    cells = _cells_with_exit(width=5, height=2)
    players = _players((1, 4, 0), (2, 0, 0))
    resolver = _RecordingResolver()
    session = session_module.GameSession(
        "chapter1", cells, players, resolver=resolver,
    )
    session.boss_defeated = True

    session.step({"type": "action", "action": "evacuate"})
    assert players[0].evacuated is True
    assert session.current_seat == 2

    with pytest.raises(session_module.SessionError, match="目标已撤离"):
        session.step({"type": "action", "action": "heal", "target": 1})
    with pytest.raises(session_module.SessionError, match="目标已撤离"):
        session.step({"type": "action", "action": "revive", "target": 1})

    assert resolver.calls == []
    assert session.current_seat == 2
    assert session.phase == session_module.PHASE_EXPLORE
    assert session.outcome is None
    assert session.snapshot()["players"][0]["pos"] is None


# ============================================================
# 6. 广播 / 快照新字段
# ============================================================

def test_snapshot_has_v13_fields():
    cells = _cells_with_exit()
    players = _players((1, 4, 0))
    session = session_module.GameSession("chapter1", cells, players)
    snap = session.snapshot()
    assert snap["boss_defeated"] is False
    assert snap["next_chapter"] is None
    assert snap["players"][0]["evacuated"] is False


# ============================================================
# 7. 敌人摆放跳过撤离点与已撤离旧格
# ============================================================

def test_enter_combat_rejects_boss_fixed_position_on_exit():
    cells = _cells_with_exit(width=5, height=2, exit_positions=((4, 0),))
    players = _players((1, 0, 0))
    session = session_module.GameSession("chapter1", cells, players)

    with pytest.raises(session_module.SessionError, match="撤离点"):
        session._enter_combat(
            [{"name": "Boss", "position": [4, 0]}], origin=(0, 0)
        )

    assert session.phase == session_module.PHASE_EXPLORE
    assert session.enemies == []


def test_spawn_skips_exit_and_vacated_cell_of_evacuated_player():
    """单行地图：origin(0,0) 被 P1 占据，(1,0) 是撤离点，(2,0) 是已撤离 P2 的旧位置。

    前两格必须跳过；已撤离者的旧位置必须视为空，所以 杂兵 必须落在 (2,0)。
    """
    cells = _cells_with_exit(width=4, height=1, exit_positions=((1, 0),))
    players = _players((1, 0, 0), (2, 2, 0))
    players[1].evacuated = True  # 模拟已撤离，但其旧 x/y 仍是 (2,0)
    session = session_module.GameSession("chapter1", cells, players)

    session._enter_combat(["杂兵"], origin=(0, 0))

    assert session.phase == session_module.PHASE_COMBAT
    assert len(session.enemies) == 1
    enemy = session.enemies[0]
    assert (enemy.x, enemy.y) == (2, 0)
    assert (enemy.x, enemy.y) not in session.exit_points
    assert session.snapshot()["players"][1]["pos"] is None


# ============================================================
# 8. 撤离者不参与回合轮转
# ============================================================

def test_evacuated_player_skipped_in_turn_rotation():
    cells = _cells_with_exit()
    players = _players((1, 4, 0), (2, 1, 1))
    session = session_module.GameSession("chapter1", cells, players)
    session.boss_defeated = True
    session.step({"type": "action", "action": "evacuate"})
    assert session.current_seat == 2
    session._advance_turn()
    assert session.current_seat == 2


def test_enemy_round_targets_only_unevacuated_players():
    cells = _cells_with_exit(width=5, height=3, exit_positions=((4, 0),))
    players = _players((1, 4, 0), (2, 1, 1))
    resolver = _RecordingResolver()
    session = session_module.GameSession(
        "chapter1", cells, players, resolver=resolver,
    )
    session.boss_defeated = True

    session.step({"type": "action", "action": "evacuate"})
    assert players[0].evacuated is True
    assert session.current_seat == 2

    # 进入一场战斗；敌人由状态机正常摆放。
    session._enter_combat(["杂兵"], origin=(1, 1))
    assert session.phase == session_module.PHASE_COMBAT
    assert len(session.enemies) == 1

    session._run_enemy_round([])
    enemy_calls = [call for call in resolver.calls if call[0] == "enemy_turn"]
    assert len(enemy_calls) == 1
    assert enemy_calls[0][1] is session.enemies[0]
    assert enemy_calls[0][2] == [players[1]]  # 已撤离的 P1 不在候选目标中


# ============================================================
# 9. Boss 战 / 普通遭遇战的完整状态机流程
# ============================================================

def test_boss_flow_clear_battle_then_evacuate_wins():
    cells = _cells_with_exit(width=5, height=3, exit_positions=((4, 0),))
    cells[(0, 0)] = Cell(event_id="E_BOSS")
    players = _players((1, 0, 0))
    engine = _EventStub(
        {"E_BOSS": {
            "title": "Boss 战", "kind": "combat",
            "effect": {"spawn": ["Boss", "杂兵"]},
        }},
        {"E_BOSS": ["Boss", "杂兵"]},
    )
    resolver = _RecordingResolver()
    session = session_module.GameSession(
        "chapter1", cells, players, event_engine=engine, resolver=resolver,
    )
    assert session.has_boss_chapter is True
    assert session.boss_defeated is False

    investigated = session.step({"type": "action", "action": "investigate"})
    assert investigated["phase"] == session_module.PHASE_COMBAT
    assert [enemy.name for enemy in session.enemies] == ["Boss", "杂兵"]
    assert session.current_seat == 1

    # 只击杀 Boss，旁边的 杂兵 仍然满血：按规则战斗立即胜利并清场回探索。
    attacked = session.step({"type": "action", "action": "attack", "target": 0})
    assert resolver.calls[0][0] == "attack"
    assert resolver.calls[0][1] is players[0]
    assert resolver.calls[0][2].name == "Boss"
    assert attacked["phase"] == session_module.PHASE_EXPLORE
    assert attacked["outcome"] is None
    assert attacked["boss_defeated"] is True
    assert attacked["enemies"] == []
    assert attacked["current_seat"] == 1
    assert any("击败 Boss" in line for line in attacked["log"])

    # 清场后还需亲自走到撤离点；Boss 已死但尚未撤离 → 不过关。
    session.step({"type": "move", "path": [[1, 0], [2, 0], [3, 0]]})
    assert (players[0].x, players[0].y) == (3, 0)
    session.step({"type": "end_turn"})
    assert session.current_seat == 1
    assert session.move_points[1] == players[0].move
    session.step({"type": "move", "path": [[4, 0]]})
    assert (players[0].x, players[0].y) == (4, 0)
    assert session.phase == session_module.PHASE_EXPLORE
    assert session.outcome is None

    finished = session.step({"type": "action", "action": "evacuate"})
    assert players[0].evacuated is True
    assert finished["phase"] == session_module.PHASE_OVER
    assert finished["outcome"] == session_module.OUTCOME_WIN
    assert finished["boss_defeated"] is True
    assert finished["next_chapter"] is None
    assert finished["players"][0]["pos"] is None


def test_ordinary_encounter_clear_keeps_boss_undefeated_and_blocks_evacuation():
    cells = _cells_with_exit(width=7, height=3, exit_positions=((3, 1),))
    cells[(3, 1)] = Cell(event_id="E_PATROL", markers=(MARKER_EXIT,))
    players = _players((1, 3, 1))
    events = {
        "E_PATROL": {
            "title": "巡逻遭遇", "kind": "combat",
            "effect": {"spawn": ["杂兵", "射手"]},
        },
        "E_BOSS": {
            "title": "Boss 战", "kind": "combat",
            "effect": {"spawn": ["Boss", "杂兵"]},
        },
    }
    engine = _EventStub(events, {"E_PATROL": ["杂兵", "射手"]})
    resolver = _RecordingResolver()
    session = session_module.GameSession(
        "chapter1", cells, players, event_engine=engine, resolver=resolver,
    )
    # 章节里有 Boss 事件，所以初始 boss_defeated=False。
    assert session.has_boss_chapter is True
    assert session.boss_defeated is False

    fought = session.step({"type": "action", "action": "investigate"})
    assert fought["phase"] == session_module.PHASE_COMBAT
    assert [enemy.name for enemy in session.enemies] == ["杂兵", "射手"]

    # 击杀第一个普通敌人：尚有另一个敌人，不结束、不置 Boss 已击败。
    after_first = session.step({"type": "action", "action": "attack", "target": 0})
    assert after_first["phase"] == session_module.PHASE_COMBAT
    assert after_first["boss_defeated"] is False
    assert len(session.enemies) == 2
    assert session.enemies[0].down is True

    # 结束玩家回合并让敌人行动（脚本敌人不伤人），回到玩家新回合。
    session.step({"type": "end_turn"})
    assert session.phase == session_module.PHASE_COMBAT
    assert session.current_seat == 1
    assert session.acted is False
    assert [call[0] for call in resolver.calls] == ["attack", "enemy_turn"]

    # 清掉最后的 射手：普通遭遇战全灭只回探索，绝不冒充 Boss 已击败。
    cleared = session.step({"type": "action", "action": "attack", "target": 1})
    assert cleared["phase"] == session_module.PHASE_EXPLORE
    assert cleared["outcome"] is None
    assert cleared["boss_defeated"] is False
    assert cleared["enemies"] == []
    assert any("敌人全灭" in line for line in cleared["log"])
    assert session.has_boss_chapter is True
    assert session.boss_defeated is False

    # 玩家本来就站在撤离格上，但 Boss 事件尚未完成 → 仍不得撤离。
    with pytest.raises(session_module.SessionError, match="Boss 未击败"):
        session.step({"type": "action", "action": "evacuate"})
    assert players[0].evacuated is False
    assert session.phase == session_module.PHASE_EXPLORE
    assert session.outcome is None


# ============================================================
# 10. Boss 章节检测三态（_scan_boss_presence）
# ============================================================

def _make_engine(events_dict):
    """用临时 JSON 构造真实 EventEngine，验证 events 数据形状与扫描兼容。"""
    tmp = tempfile.TemporaryDirectory()
    tmp_path = Path(tmp.name)
    (tmp_path / "chapterX.json").write_text(
        json.dumps({"chapter": "chapterX", "events": events_dict}, ensure_ascii=False),
        encoding="utf-8",
    )
    engine = EventEngine("chapterX", events_dir=tmp_path)
    engine._tmpdir = tmp  # 持有以防被 GC 清理
    return engine


def test_boss_scan_none_when_no_event_engine():
    """event_engine=None 时保守 False，靠 _enter_combat 动态推断。"""
    session, players = _enter_combat_session(boss_defeated=False)
    assert session.has_boss_chapter is False
    assert session.boss_defeated is False
    with pytest.raises(session_module.SessionError, match="Boss 未击败"):
        session.step({"type": "action", "action": "evacuate"})


def test_boss_scan_true_when_chapter_has_boss():
    engine = _make_engine({
        "E_BOSS": {
            "title": "Boss 战", "kind": "combat", "once": False,
            "effect": {"spawn": ["Boss", "杂兵"]},
        }
    })
    cells = _cells_with_exit()
    players = _players((1, 4, 0))
    session = session_module.GameSession(
        "chapter1", cells, players, event_engine=engine,
    )
    assert session.has_boss_chapter is True
    assert session.boss_defeated is False


def test_boss_scan_false_when_chapter_has_no_boss():
    engine = _make_engine({
        "E_PATROL": {
            "title": "巡逻遭遇", "kind": "combat", "once": False,
            "effect": {"spawn": ["杂兵"]},
        }
    })
    cells = _cells_with_exit()
    players = _players((1, 4, 0))
    session = session_module.GameSession(
        "chapter1", cells, players, event_engine=engine,
    )
    assert session.has_boss_chapter is False
    assert session.boss_defeated is True  # 无 Boss 章节自动满足
    session.step({"type": "action", "action": "evacuate"})
    assert players[0].evacuated is True
