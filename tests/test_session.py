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


class ScriptedResolver:
    """可脚本化战斗结算：记录调用，并用 effect 落地血量变化 / 击杀 / 倒地。"""

    def __init__(self, effect=None):
        self.calls = []
        self.effect = effect

    def resolve(self, action, actor, target):
        self.calls.append((action, actor, target))
        detail = {"log": []}
        if self.effect is not None:
            detail.update(self.effect(action, actor, target) or {})
        return detail


def start_combat(enemy_names, players, resolver):
    """让 seat 1 的玩家调查战斗调查点，进入战斗阶段。"""
    cells = make_cells()
    cells[(0, 0)] = session_module.Cell(event_id="ambush-01")
    engine = FakeEventEngine(
        {
            "ambush-01": EventResult(
                event_id="ambush-01",
                title="伏击",
                kind="combat",
                spawn_request={"enemies": list(enemy_names)},
            )
        }
    )
    game = GameSession(
        chapter_id="chapter1",
        cells=cells,
        players=players,
        event_engine=engine,
        resolver=resolver,
    )
    game.step({"type": "action", "action": "investigate"})
    return game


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
    assert [enemy.name for enemy in game.enemies] == ["杂兵", "杂兵"]
    assert game.active_side == session_module.SIDE_PLAYERS
    assert game.current_seat == 1
    assert result["phase"] == session_module.PHASE_COMBAT
    assert [enemy["name"] for enemy in result["enemies"]] == ["杂兵", "杂兵"]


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
    assert game.enemies == []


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
    game = start_combat(["杂兵"], [make_player(seat=1)], ScriptedResolver())

    with pytest.raises(SessionError):
        game.step({"type": "move", "path": [[1, 0]]})
    with pytest.raises(SessionError):
        game.step({"type": "action", "action": "investigate"})


def test_combat_spawns_enemies_with_config_stats():
    players = [make_player(seat=1), make_player(seat=2, x=1, y=1)]
    game = start_combat(["杂兵", "射手"], players, ScriptedResolver())

    assert game.phase == session_module.PHASE_COMBAT
    assert [(e.name, e.hp, e.max_hp, e.boss) for e in game.enemies] == [
        ("杂兵", 8, 8, False),
        ("射手", 6, 6, False),
    ]


def test_combat_alternates_player_round_and_enemy_round():
    players = [make_player(seat=1), make_player(seat=2, x=1, y=1)]
    resolver = ScriptedResolver()
    game = start_combat(["杂兵", "射手"], players, resolver)
    resolver.calls.clear()

    first_attack = game.step({"type": "action", "action": "attack", "target": 0})

    assert [call[0] for call in resolver.calls] == ["attack"]

    first = game.step({"type": "end_turn"})
    assert first["current_seat"] == 2
    assert first["side"] == session_module.SIDE_PLAYERS

    second_attack = game.step({"type": "action", "action": "attack", "target": 0})

    # 全队行动完才轮到敌人，敌人各行动一次后回到玩家侧首个存活座位
    second = game.step({"type": "end_turn"})
    assert [call[0] for call in resolver.calls] == [
        "attack",
        "attack",
        "enemy_turn",
        "enemy_turn",
    ]
    assert [call[1].name for call in resolver.calls[2:]] == ["杂兵", "射手"]
    assert second["current_seat"] == 1
    assert second["side"] == session_module.SIDE_PLAYERS
    assert second["phase"] == session_module.PHASE_COMBAT


def test_downed_enemies_skip_their_turn():
    def effect(action, actor, target):
        if action == "attack":
            target.hp = 0
        return None

    resolver = ScriptedResolver(effect)
    game = start_combat(["杂兵", "射手"], [make_player(seat=1)], resolver)

    game.step({"type": "action", "action": "attack", "target": 0})
    game.step({"type": "end_turn"})

    assert [call[0] for call in resolver.calls] == ["attack", "enemy_turn"]
    assert resolver.calls[1][1].name == "射手"
    assert game.current_seat == 1


def test_defeating_the_boss_wins_the_battle():
    def kill_all_attack(action, actor, target):
        if action == "attack":
            target.hp = 0
        return None

    game = start_combat(
        ["Boss", "杂兵"], [make_player(seat=1)], ScriptedResolver(kill_all_attack)
    )

    # Boss + 杂兵 两个敌人；攻击 target 0（Boss）→ end_turn → 敌人轮完 → 攻击 target 1（杂兵）
    game.step({"type": "action", "action": "attack", "target": 0})
    game.step({"type": "end_turn"})
    game.step({"type": "action", "action": "attack", "target": 1})
    game.step({"type": "end_turn"})

    # v1.3: 击败 Boss + 敌人全灭 → 回 EXPLORE，不是直接 OVER
    assert game.phase == session_module.PHASE_EXPLORE
    assert game.outcome is None
    assert game.boss_defeated is True
    assert game.enemies == []


def test_clearing_all_enemies_wins_when_there_is_no_boss():
    def effect(action, actor, target):
        if action == "attack":
            target.hp = 0
        return None

    resolver = ScriptedResolver(effect)
    game = start_combat(["杂兵", "杂兵"], [make_player(seat=1)], resolver)

    game.step({"type": "action", "action": "attack", "target": 0})
    game.step({"type": "end_turn"})
    result = game.step({"type": "action", "action": "attack", "target": 1})

    # v1.3 + G1 边界修复: 无 Boss 遭遇战清完 → 回 EXPLORE，
    # 且 _enter_combat 根据 spawn 无 Boss 推断 boss_defeated=True。
    assert game.phase == session_module.PHASE_EXPLORE
    assert game.outcome is None
    assert game.boss_defeated is True
    assert game.enemies == []
    assert "敌人全灭，返回探索阶段" in result["log"]


def test_all_players_downed_loses_the_battle():
    def effect(action, actor, target):
        if action == "enemy_turn":
            for player in target:
                player.take_damage(player.hp)
        return None

    players = [make_player(seat=1), make_player(seat=2, x=1, y=1)]
    game = start_combat(["杂兵"], players, ScriptedResolver(effect))

    game.step({"type": "end_turn"})
    result = game.step({"type": "end_turn"})

    assert game.phase == session_module.PHASE_OVER
    assert game.outcome == session_module.OUTCOME_LOSE
    assert result["outcome"] == session_module.OUTCOME_LOSE
    assert "全体玩家倒地，战斗失败" in result["log"]
    with pytest.raises(SessionError):
        game.step({"type": "action", "action": "attack", "target": 0})


def test_attack_rejects_invalid_enemy_target():
    players = [make_player(seat=1), make_player(seat=2, x=1, y=1)]
    game = start_combat(["杂兵"], players, ScriptedResolver())

    with pytest.raises(SessionError):
        game.step({"type": "action", "action": "attack"})
    with pytest.raises(SessionError):
        game.step({"type": "action", "action": "attack", "target": 3})

    assert game.current_seat == 1


def test_explore_move_then_combat_to_victory_is_reproducible():
    def play():
        cells = make_cells()
        cells[(1, 0)] = session_module.Cell(event_id="ambush-01")
        engine = FakeEventEngine(
            {
                "ambush-01": EventResult(
                    event_id="ambush-01",
                    title="伏击",
                    kind="combat",
                    spawn_request={"enemies": ["Boss", "杂兵"]},
                )
            }
        )

        def effect(action, actor, target):
            if action == "attack":
                target.hp = 0
            return None

        game = GameSession(
            chapter_id="chapter1",
            cells=cells,
            players=[make_player(seat=1), make_player(seat=2, x=1, y=1)],
            event_engine=engine,
            resolver=ScriptedResolver(effect),
        )
        snapshots = [game.step({"type": "move", "path": [[1, 0]]})]
        snapshots.append(game.step({"type": "action", "action": "investigate"}))
        snapshots.append(
            game.step({"type": "action", "action": "attack", "target": 0})
        )
        snapshots.append(
            game.step({"type": "end_turn"})
        )
        snapshots.append(
            game.step({"type": "action", "action": "attack", "target": 1})
        )
        snapshots.append(
            game.step({"type": "end_turn"})
        )
        return snapshots

    first, second = play(), play()

    assert first == second
    assert [snap["phase"] for snap in first] == [
        session_module.PHASE_EXPLORE,
        session_module.PHASE_COMBAT,
        session_module.PHASE_COMBAT,   # 杀 Boss，杂兵还在
        session_module.PHASE_COMBAT,   # end_turn → 敌人轮完 → 回玩家
        session_module.PHASE_EXPLORE,  # 杀杂兵 → 敌人全灭 → 回探索
        session_module.PHASE_EXPLORE,  # end_turn 正常探索换座
    ]
    # v1.3: 击败 Boss + 清完敌人 → 回 EXPLORE 等撤离；outcome 仍为 None
    assert first[-1]["outcome"] is None
    assert first[-1]["boss_defeated"] is True


def test_snapshot_describes_initial_state_without_stepping():
    players = [make_player(seat=1), make_player(seat=2, x=1, y=1)]
    game = GameSession(chapter_id="chapter1", cells=make_cells(), players=players)

    snapshot = game.snapshot()

    assert snapshot["type"] == "broadcast"
    assert snapshot["phase"] == session_module.PHASE_EXPLORE
    assert snapshot["current_seat"] == 1
    assert [p["seat"] for p in snapshot["players"]] == [1, 2]
    assert snapshot["log"] == []
    assert game.log == []
    assert game.move_points == {1: 3}


def test_snapshot_carries_next_chapter_interface():
    players = [make_player(seat=1)]
    game = GameSession(chapter_id="chapter1", cells=make_cells(), players=players)

    assert game.snapshot()["next_chapter"] is None

    game.next_chapter = "chapter2"

    assert game.snapshot()["next_chapter"] == "chapter2"


def test_snapshot_player_view_carries_weapon_range():
    player = PlayerCharacter("玩家1", "战士", 1, weapon="长弓")
    game = GameSession(chapter_id="chapter1", cells=make_cells(), players=[player])

    snapshot = game.snapshot()

    assert snapshot["players"][0]["range"] == player.weapon_range == 4


def test_explore_phase_rejects_attack():
    players = [make_player(seat=1), make_player(seat=2, x=1, y=1)]
    game = GameSession(
        chapter_id="chapter1",
        cells=make_cells(),
        players=players,
        resolver=FakeResolver(),
    )

    with pytest.raises(SessionError):
        game.step({"type": "action", "action": "attack", "target": 2})

    assert game.current_seat == 1
    assert players[1].hp == players[1].max_hp


def test_state_machine_imports_neither_pygame_nor_socket():
    source = Path(session_module.__file__).read_text(encoding="utf-8")

    assert "import pygame" not in source
    assert "import socket" not in source


# ---- PR #62 验收 9：死敌人尸体格 / 活敌人中间格回归（_handle_move 层）----


def _set_up_dead_enemy_game():
    """进入战斗并把敌人摆到指定格子，返回 (game, enemy)。

    使用 start_combat 默认的 3x3 地图，玩家在 (0,0)，敌人后续手动挪到目标格。
    """
    resolver = ScriptedResolver()
    game = start_combat(["杂兵"], [make_player(seat=1, x=0, y=0)], resolver)
    return game, game.enemies[0]


def test_dead_enemy_cell_on_normal_terrain_costs_one():
    """尸体格是普通地形：走上去耗 1 点。"""
    game, enemy = _set_up_dead_enemy_game()
    enemy.x, enemy.y = 0, 1
    enemy.hp = 0  # 倒地：down=True

    before = game.move_points[1]
    game.step({"type": "move", "path": [[0, 1]]})
    after = game.move_points[1]

    assert before - after == 1
    assert (game.players[0].x, game.players[0].y) == (0, 1)


def test_dead_enemy_cell_on_difficult_terrain_costs_two():
    """尸体格是困难地形：走上去耗 2 点（按地形原价计）。"""
    cells = make_cells(5, 5)
    cells[(0, 0)] = session_module.Cell(event_id="ambush-01")
    cells[(0, 1)] = session_module.Cell(terrain=config.TERRAIN_DIFFICULT)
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
    resolver = ScriptedResolver()
    game = GameSession(
        chapter_id="chapter1",
        cells=cells,
        players=[make_player(seat=1, x=0, y=0)],
        event_engine=engine,
        resolver=resolver,
    )
    game.step({"type": "action", "action": "investigate"})

    enemy = game.enemies[0]
    enemy.x, enemy.y = 0, 1
    enemy.hp = 0

    before = game.move_points[1]
    game.step({"type": "move", "path": [[0, 1]]})
    after = game.move_points[1]

    assert before - after == 2
    assert (game.players[0].x, game.players[0].y) == (0, 1)


def test_dead_enemy_cell_is_valid_destination():
    """路径终点是死敌人尸体格：不报错，成功到达。"""
    game, enemy = _set_up_dead_enemy_game()
    enemy.x, enemy.y = 2, 0  # 玩家走两步就能到
    enemy.hp = 0

    game.step({"type": "move", "path": [[1, 0], [2, 0]]})

    assert (game.players[0].x, game.players[0].y) == (2, 0)


def test_live_enemy_at_destination_raises_session_error():
    """路径终点是活敌人 → SessionError。"""
    game, enemy = _set_up_dead_enemy_game()
    enemy.x, enemy.y = 1, 0
    enemy.hp = 5  # 保持活

    with pytest.raises(SessionError, match="目标格已被占据"):
        game.step({"type": "move", "path": [[1, 0]]})


def test_crossing_live_enemy_in_between_costs_two():
    """活敌人中间格：固定耗 2 点（不是普通地形 1 点）。"""
    game, enemy = _set_up_dead_enemy_game()
    enemy.x, enemy.y = 1, 0
    enemy.hp = 5  # 保持活

    before = game.move_points[1]
    # 玩家走 (0,0) → (1,0)（活敌人格，中间格但活敌人中间格固定 2 点）→ 不对，(1,0) 是终点！
    # 应该让活敌人在中间，终点在更远：(0,0) → (1,0)（活敌人中间格，固定2）→ (2,0)（普通地形1）
    game.step({"type": "move", "path": [[1, 0], [2, 0]]})
    after = game.move_points[1]

    assert before - after == 3  # 活敌人中间格 2 + 普通地形 1
    assert (game.players[0].x, game.players[0].y) == (2, 0)
