"""对局状态机测试：初始化与探索阶段（issue #5）。

状态机不依赖 pygame / socket，角色与事件引擎用假件驱动，
地图用「坐标 -> 格子」字典直接构造，便于纯逻辑单测。
"""

import random
from pathlib import Path

import pytest

from game import config, session as session_module
from game.session import GameSession, SessionError


class FakePlayer:
    """最小角色假件：字段与状态机依赖的角色接口一致。"""

    def __init__(self, seat, pos, hp=10, max_hp=10, move=3, downed=False, name=None):
        self.seat = seat
        self.pos = tuple(pos)
        self.name = name or f"玩家{seat}"
        self.hp = hp
        self.max_hp = max_hp
        self.move = move
        self.move_points = 0
        self.downed = downed


def make_cells(width=3, height=3):
    return {
        (x, y): session_module.Cell()
        for x in range(width)
        for y in range(height)
    }


def test_first_turn_goes_to_lowest_seat_alive():
    players = [
        FakePlayer(seat=2, pos=(0, 2)),
        FakePlayer(seat=0, pos=(0, 0), hp=0, downed=True),
        FakePlayer(seat=1, pos=(1, 0)),
    ]

    game = GameSession(chapter_id="chapter1", cells=make_cells(), players=players)

    assert game.phase == session_module.PHASE_EXPLORE
    assert game.current_seat == 1
    assert players[2].move_points == 3
    assert players[0].move_points == 0
    assert players[1].move_points == 0


def test_move_along_path_spends_move_points():
    player = FakePlayer(seat=0, pos=(0, 0))
    game = GameSession(chapter_id="chapter1", cells=make_cells(), players=[player])

    result = game.step({"type": "move", "path": [[1, 0], [1, 1]]})

    assert player.pos == (1, 1)
    assert player.move_points == 1
    assert result["type"] == "broadcast"
    assert result["players"][0]["pos"] == [1, 1]


def test_blocked_terrain_cannot_be_entered():
    cells = make_cells()
    cells[(1, 0)] = session_module.Cell(terrain=config.TERRAIN_BLOCKED)
    player = FakePlayer(seat=0, pos=(0, 0))
    game = GameSession(chapter_id="chapter1", cells=cells, players=[player])

    with pytest.raises(SessionError):
        game.step({"type": "move", "path": [[1, 0]]})

    assert player.pos == (0, 0)
    assert player.move_points == 3


def test_difficult_terrain_costs_extra_move_point():
    cells = make_cells()
    cells[(1, 0)] = session_module.Cell(terrain=config.TERRAIN_DIFFICULT)
    player = FakePlayer(seat=0, pos=(0, 0))
    game = GameSession(chapter_id="chapter1", cells=cells, players=[player])

    game.step({"type": "move", "path": [[1, 0]]})

    assert player.pos == (1, 0)
    assert player.move_points == 1


def test_move_rejected_when_move_points_run_out():
    player = FakePlayer(seat=0, pos=(0, 0), move=1)
    game = GameSession(chapter_id="chapter1", cells=make_cells(), players=[player])

    with pytest.raises(SessionError):
        game.step({"type": "move", "path": [[1, 0], [2, 0]]})

    assert player.pos == (0, 0)
    assert player.move_points == 1


def test_move_requires_adjacent_steps():
    player = FakePlayer(seat=0, pos=(0, 0))
    game = GameSession(chapter_id="chapter1", cells=make_cells(), players=[player])

    with pytest.raises(SessionError):
        game.step({"type": "move", "path": [[2, 0]]})


class FakeEventResult:
    def __init__(self, spawn_request=None, log=None):
        self.spawn_request = spawn_request
        self.log = log or []


class FakeEventEngine:
    def __init__(self, results=None):
        self.results = results or {}
        self.calls = []

    def run(self, event_id, context):
        self.calls.append((event_id, context))
        return self.results.get(event_id, FakeEventResult())


class FakeResolver:
    def __init__(self):
        self.calls = []

    def resolve(self, action, actor, target):
        self.calls.append((action, actor, target))
        return {"action": action}


def test_investigate_runs_event_and_passes_turn():
    cells = make_cells()
    cells[(0, 0)] = session_module.Cell(event_id="trap-01")
    engine = FakeEventEngine()
    players = [FakePlayer(seat=0, pos=(0, 0)), FakePlayer(seat=1, pos=(1, 1))]
    game = GameSession(
        chapter_id="chapter1", cells=cells, players=players, event_engine=engine
    )

    game.step({"type": "action", "action": "investigate"})

    assert engine.calls[0][0] == "trap-01"
    assert engine.calls[0][1]["actor"] is players[0]
    assert game.current_seat == 1
    assert game.phase == session_module.PHASE_EXPLORE


def test_investigation_point_is_one_shot():
    cells = make_cells()
    cells[(0, 0)] = session_module.Cell(event_id="trap-01")
    engine = FakeEventEngine()
    players = [FakePlayer(seat=0, pos=(0, 0)), FakePlayer(seat=1, pos=(1, 1))]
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
    spawn = {"enemy": "杂兵", "count": 2}
    engine = FakeEventEngine({"ambush-01": FakeEventResult(spawn_request=spawn)})
    players = [FakePlayer(seat=0, pos=(0, 0)), FakePlayer(seat=1, pos=(1, 1))]
    game = GameSession(
        chapter_id="chapter1", cells=cells, players=players, event_engine=engine
    )

    result = game.step({"type": "action", "action": "investigate"})

    assert game.phase == session_module.PHASE_COMBAT
    assert game.pending_spawn == spawn
    assert game.current_seat == 0
    assert result["phase"] == session_module.PHASE_COMBAT


def test_investigate_without_event_engine_is_rejected():
    cells = make_cells()
    cells[(0, 0)] = session_module.Cell(event_id="trap-01")
    player = FakePlayer(seat=0, pos=(0, 0))
    game = GameSession(chapter_id="chapter1", cells=cells, players=[player])

    with pytest.raises(SessionError):
        game.step({"type": "action", "action": "investigate"})


def test_revive_requires_downed_target():
    players = [FakePlayer(seat=0, pos=(0, 0)), FakePlayer(seat=1, pos=(1, 1))]
    resolver = FakeResolver()
    game = GameSession(
        chapter_id="chapter1", cells=make_cells(), players=players, resolver=resolver
    )

    with pytest.raises(SessionError):
        game.step({"type": "action", "action": "revive", "target": 1})


def test_combat_actions_go_through_resolver_once_per_turn():
    players = [
        FakePlayer(seat=0, pos=(0, 0)),
        FakePlayer(seat=1, pos=(1, 1), hp=0, downed=True),
        FakePlayer(seat=2, pos=(2, 2)),
    ]
    resolver = FakeResolver()
    game = GameSession(
        chapter_id="chapter1", cells=make_cells(), players=players, resolver=resolver
    )

    game.step({"type": "action", "action": "revive", "target": 1})

    assert resolver.calls == [("revive", players[0], players[1])]
    # 行动结束即换人，倒地的 seat 1 被跳过
    assert game.current_seat == 2
    assert players[2].move_points == 3


def test_end_turn_skips_downed_players_and_wraps():
    players = [
        FakePlayer(seat=0, pos=(0, 0)),
        FakePlayer(seat=1, pos=(1, 0), hp=0, downed=True),
        FakePlayer(seat=2, pos=(2, 0)),
    ]
    game = GameSession(chapter_id="chapter1", cells=make_cells(), players=players)

    game.step({"type": "end_turn"})
    assert game.current_seat == 2

    game.step({"type": "end_turn"})
    assert game.current_seat == 0


def test_injected_rng_reaches_event_context():
    cells = make_cells()
    cells[(0, 0)] = session_module.Cell(event_id="trap-01")
    rng = random.Random(7)
    engine = FakeEventEngine()
    game = GameSession(
        chapter_id="chapter1",
        cells=cells,
        players=[FakePlayer(seat=0, pos=(0, 0))],
        event_engine=engine,
        rng=rng,
    )

    game.step({"type": "action", "action": "investigate"})

    assert engine.calls[0][1]["rng"] is rng


def test_state_machine_imports_neither_pygame_nor_socket():
    source = Path(session_module.__file__).read_text(encoding="utf-8")

    assert "import pygame" not in source
    assert "import socket" not in source


def test_combat_phase_rejects_explore_intents():
    cells = make_cells()
    cells[(0, 0)] = session_module.Cell(event_id="ambush-01")
    engine = FakeEventEngine(
        {"ambush-01": FakeEventResult(spawn_request={"enemy": "杂兵", "count": 1})}
    )
    players = [FakePlayer(seat=0, pos=(0, 0)), FakePlayer(seat=1, pos=(1, 1))]
    game = GameSession(
        chapter_id="chapter1", cells=cells, players=players, event_engine=engine
    )
    game.step({"type": "action", "action": "investigate"})

    with pytest.raises(SessionError):
        game.step({"type": "move", "path": [[1, 0]]})
    with pytest.raises(SessionError):
        game.step({"type": "end_turn"})


def test_attack_requires_a_target():
    players = [FakePlayer(seat=0, pos=(0, 0)), FakePlayer(seat=1, pos=(1, 1))]
    game = GameSession(
        chapter_id="chapter1",
        cells=make_cells(),
        players=players,
        resolver=FakeResolver(),
    )

    with pytest.raises(SessionError):
        game.step({"type": "action", "action": "attack"})


def test_investigation_point_is_keyed_by_event_not_position():
    cells = make_cells()
    cells[(0, 0)] = session_module.Cell(event_id="trap-01")
    engine = FakeEventEngine()
    players = [FakePlayer(seat=0, pos=(0, 0)), FakePlayer(seat=1, pos=(1, 1))]
    game = GameSession(
        chapter_id="chapter1", cells=cells, players=players, event_engine=engine
    )

    game.step({"type": "action", "action": "investigate"})
    game.cells[(0, 0)] = session_module.Cell(event_id="reward-02")
    game.step({"type": "end_turn"})
    game.step({"type": "action", "action": "investigate"})

    assert [call[0] for call in engine.calls] == ["trap-01", "reward-02"]


class ExplodingEventEngine(FakeEventEngine):
    def run(self, event_id, context):
        self.calls.append((event_id, context))
        raise RuntimeError("事件结算失败")


def test_failed_event_does_not_consume_investigation_point():
    cells = make_cells()
    cells[(0, 0)] = session_module.Cell(event_id="trap-01")
    engine = ExplodingEventEngine()
    game = GameSession(
        chapter_id="chapter1",
        cells=cells,
        players=[FakePlayer(seat=0, pos=(0, 0))],
        event_engine=engine,
    )

    with pytest.raises(RuntimeError):
        game.step({"type": "action", "action": "investigate"})
    with pytest.raises(RuntimeError):
        game.step({"type": "action", "action": "investigate"})

    assert len(engine.calls) == 2
