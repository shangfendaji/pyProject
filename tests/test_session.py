"""对局状态机测试：初始化与探索阶段（issue #5，接口对齐 #3）。

状态机不依赖 pygame / socket；角色用真实 PlayerCharacter，
事件引擎用假件（真实 EventEngine 需读 data/events/*.json，属集成层）。
"""

from pathlib import Path

import pytest

from game import config, session as session_module
from game.character import PlayerCharacter
from game.event import EventResult
from game.session import GameSession, SessionError


def make_cells(width=3, height=3):
    return {
        (x, y): session_module.Cell()
        for x in range(width)
        for y in range(height)
    }


def make_player(seat, x=0, y=0, hp=None):
    return PlayerCharacter(f"玩家{seat}", "战士", seat, x=x, y=y, hp=hp)


class FakeEventEngine:
    """假事件引擎：签名与 game.event.EventEngine.run 一致（keyword-only）。"""

    def __init__(self, results=None):
        self.results = results or {}
        self.calls = []

    def run(self, event_id, *, trigger=None, party=None, consumed=None):
        self.calls.append({"event_id": event_id, "trigger": trigger, "party": party})
        if consumed is not None and event_id in consumed:
            return None
        result = self.results.get(event_id) or EventResult(
            event_id=event_id, title=event_id, kind="reward", message=f"{event_id} 已结算"
        )
        if consumed is not None and result.consumed:
            consumed.add(event_id)
        return result


class ExplodingEventEngine(FakeEventEngine):
    def run(self, event_id, *, trigger=None, party=None, consumed=None):
        self.calls.append({"event_id": event_id, "trigger": trigger, "party": party})
        raise RuntimeError("事件结算失败")


class FakeResolver:
    def __init__(self):
        self.calls = []

    def resolve(self, action, actor, target):
        self.calls.append((action, actor, target))
        return {"action": action}


def test_first_turn_goes_to_lowest_seat_alive():
    players = [make_player(seat=3), make_player(seat=1), make_player(seat=2, hp=0)]

    game = GameSession(chapter_id="chapter1", cells=make_cells(), players=players)

    assert game.phase == session_module.PHASE_EXPLORE
    assert game.current_seat == 1
    assert game.move_points == {1: 3}


def test_move_along_path_spends_move_points():
    player = make_player(seat=1, x=0, y=0)
    game = GameSession(chapter_id="chapter1", cells=make_cells(), players=[player])

    result = game.step({"type": "move", "path": [[1, 0], [1, 1]]})

    assert (player.x, player.y) == (1, 1)
    assert game.move_points[1] == 1
    assert result["type"] == "broadcast"
    assert result["players"][0]["pos"] == [1, 1]


def test_move_points_are_not_written_into_character():
    player = make_player(seat=1)
    game = GameSession(chapter_id="chapter1", cells=make_cells(), players=[player])

    game.step({"type": "move", "path": [[1, 0]]})

    assert not hasattr(player, "move_points")
    assert player.to_dict().get("move_points") is None


def test_blocked_terrain_cannot_be_entered():
    cells = make_cells()
    cells[(1, 0)] = session_module.Cell(terrain=config.TERRAIN_BLOCKED)
    player = make_player(seat=1)
    game = GameSession(chapter_id="chapter1", cells=cells, players=[player])

    with pytest.raises(SessionError):
        game.step({"type": "move", "path": [[1, 0]]})

    assert (player.x, player.y) == (0, 0)
    assert game.move_points[1] == 3


def test_difficult_terrain_costs_extra_move_point():
    cells = make_cells()
    cells[(1, 0)] = session_module.Cell(terrain=config.TERRAIN_DIFFICULT)
    player = make_player(seat=1)
    game = GameSession(chapter_id="chapter1", cells=cells, players=[player])

    game.step({"type": "move", "path": [[1, 0]]})

    assert (player.x, player.y) == (1, 0)
    assert game.move_points[1] == 1


def test_move_rejected_when_move_points_run_out():
    cells = make_cells()
    cells[(1, 0)] = session_module.Cell(terrain=config.TERRAIN_DIFFICULT)
    cells[(2, 0)] = session_module.Cell(terrain=config.TERRAIN_DIFFICULT)
    player = make_player(seat=1)
    game = GameSession(chapter_id="chapter1", cells=cells, players=[player])

    with pytest.raises(SessionError):
        game.step({"type": "move", "path": [[1, 0], [2, 0]]})

    assert (player.x, player.y) == (0, 0)
    assert game.move_points[1] == 3


def test_move_requires_adjacent_steps():
    player = make_player(seat=1)
    game = GameSession(chapter_id="chapter1", cells=make_cells(), players=[player])

    with pytest.raises(SessionError):
        game.step({"type": "move", "path": [[2, 0]]})


def test_investigate_runs_event_and_passes_turn():
    cells = make_cells()
    cells[(0, 0)] = session_module.Cell(event_id="trap-01")
    engine = FakeEventEngine()
    players = [make_player(seat=1, x=0, y=0), make_player(seat=2, x=1, y=1)]
    game = GameSession(
        chapter_id="chapter1", cells=cells, players=players, event_engine=engine
    )

    result = game.step({"type": "action", "action": "investigate"})

    call = engine.calls[0]
    assert call["event_id"] == "trap-01"
    assert call["trigger"] is players[0]
    assert call["party"] == players
    assert "trap-01 已结算" in result["log"]
    assert game.current_seat == 2
    assert game.phase == session_module.PHASE_EXPLORE


def test_investigation_point_is_one_shot():
    cells = make_cells()
    cells[(0, 0)] = session_module.Cell(event_id="trap-01")
    engine = FakeEventEngine()
    players = [make_player(seat=1), make_player(seat=2, x=1, y=1)]
    game = GameSession(
        chapter_id="chapter1", cells=cells, players=players, event_engine=engine
    )

    game.step({"type": "action", "action": "investigate"})
    game.step({"type": "end_turn"})

    with pytest.raises(SessionError):
        game.step({"type": "action", "action": "investigate"})


def test_combat_event_switches_phase_and_keeps_turn():
    cells = make_cells()
    cells[(0, 0)] = session_module.Cell(event_id="ambush-01")
    engine = FakeEventEngine(
        {
            "ambush-01": EventResult(
                event_id="ambush-01",
                title="伏击",
                kind="combat",
                spawn_request={"enemies": ["杂兵", "杂兵"]},
            )
        }
    )
    players = [make_player(seat=1), make_player(seat=2, x=1, y=1)]
    game = GameSession(
        chapter_id="chapter1", cells=cells, players=players, event_engine=engine
    )

    result = game.step({"type": "action", "action": "investigate"})

    assert game.phase == session_module.PHASE_COMBAT
    assert game.pending_spawn == {"enemies": ["杂兵", "杂兵"]}
    assert game.current_seat == 1
    assert result["phase"] == session_module.PHASE_COMBAT


def test_reward_event_with_empty_spawn_stays_in_explore():
    cells = make_cells()
    cells[(0, 0)] = session_module.Cell(event_id="reward-01")
    engine = FakeEventEngine(
        {
            "reward-01": EventResult(
                event_id="reward-01",
                title="宝箱",
                kind="reward",
                message="打开宝箱",
                heal={1: 5},
            )
        }
    )
    players = [make_player(seat=1), make_player(seat=2, x=1, y=1)]
    game = GameSession(
        chapter_id="chapter1", cells=cells, players=players, event_engine=engine
    )

    game.step({"type": "action", "action": "investigate"})

    assert game.phase == session_module.PHASE_EXPLORE
    assert game.pending_spawn is None


def test_investigate_without_event_engine_is_rejected():
    cells = make_cells()
    cells[(0, 0)] = session_module.Cell(event_id="trap-01")
    game = GameSession(
        chapter_id="chapter1", cells=cells, players=[make_player(seat=1)]
    )

    with pytest.raises(SessionError):
        game.step({"type": "action", "action": "investigate"})


def test_investigation_point_is_keyed_by_event_not_position():
    cells = make_cells()
    cells[(0, 0)] = session_module.Cell(event_id="trap-01")
    engine = FakeEventEngine()
    players = [make_player(seat=1), make_player(seat=2, x=1, y=1)]
    game = GameSession(
        chapter_id="chapter1", cells=cells, players=players, event_engine=engine
    )

    game.step({"type": "action", "action": "investigate"})
    game.cells[(0, 0)] = session_module.Cell(event_id="reward-02")
    game.step({"type": "end_turn"})
    game.step({"type": "action", "action": "investigate"})

    assert [call["event_id"] for call in engine.calls] == ["trap-01", "reward-02"]


def test_failed_event_does_not_consume_investigation_point():
    cells = make_cells()
    cells[(0, 0)] = session_module.Cell(event_id="trap-01")
    engine = ExplodingEventEngine()
    game = GameSession(
        chapter_id="chapter1",
        cells=cells,
        players=[make_player(seat=1)],
        event_engine=engine,
    )

    with pytest.raises(RuntimeError):
        game.step({"type": "action", "action": "investigate"})
    with pytest.raises(RuntimeError):
        game.step({"type": "action", "action": "investigate"})

    assert len(engine.calls) == 2
    assert game.consumed_events == set()


def test_revive_requires_downed_target():
    players = [make_player(seat=1), make_player(seat=2, x=1, y=1)]
    game = GameSession(
        chapter_id="chapter1",
        cells=make_cells(),
        players=players,
        resolver=FakeResolver(),
    )

    with pytest.raises(SessionError):
        game.step({"type": "action", "action": "revive", "target": 2})


def test_attack_requires_a_target():
    players = [make_player(seat=1), make_player(seat=2, x=1, y=1)]
    game = GameSession(
        chapter_id="chapter1",
        cells=make_cells(),
        players=players,
        resolver=FakeResolver(),
    )

    with pytest.raises(SessionError):
        game.step({"type": "action", "action": "attack"})


def test_combat_actions_go_through_resolver_once_per_turn():
    players = [
        make_player(seat=1),
        make_player(seat=2, x=1, y=1, hp=0),
        make_player(seat=3, x=2, y=2),
    ]
    resolver = FakeResolver()
    game = GameSession(
        chapter_id="chapter1", cells=make_cells(), players=players, resolver=resolver
    )

    game.step({"type": "action", "action": "revive", "target": 2})

    assert resolver.calls == [("revive", players[0], players[1])]
    # 行动结束即换人，倒地的 seat 2 被跳过
    assert game.current_seat == 3
    assert game.move_points[3] == 3


def test_end_turn_skips_downed_players_and_wraps():
    players = [
        make_player(seat=1),
        make_player(seat=2, x=1, y=0, hp=0),
        make_player(seat=3, x=2, y=0),
    ]
    game = GameSession(chapter_id="chapter1", cells=make_cells(), players=players)

    game.step({"type": "end_turn"})
    assert game.current_seat == 3

    game.step({"type": "end_turn"})
    assert game.current_seat == 1


def test_combat_phase_rejects_explore_intents():
    cells = make_cells()
    cells[(0, 0)] = session_module.Cell(event_id="ambush-01")
    engine = FakeEventEngine(
        {
            "ambush-01": EventResult(
                event_id="ambush-01",
                title="伏击",
                kind="combat",
                spawn_request={"enemies": ["杂兵"]},
            )
        }
    )
    game = GameSession(
        chapter_id="chapter1",
        cells=cells,
        players=[make_player(seat=1)],
        event_engine=engine,
    )
    game.step({"type": "action", "action": "investigate"})

    with pytest.raises(SessionError):
        game.step({"type": "move", "path": [[1, 0]]})
    with pytest.raises(SessionError):
        game.step({"type": "end_turn"})


def test_state_machine_imports_neither_pygame_nor_socket():
    source = Path(session_module.__file__).read_text(encoding="utf-8")

    assert "import pygame" not in source
    assert "import socket" not in source
