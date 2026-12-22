"""输入模块测试（ticket #30/#31/#32）：点击/按键 → 状态机意图。"""

from game import session
from game.board import Cell, load_map
from game.character import PlayerCharacter
from game.event import EventEngine
from game.main import build_local_session
from game.session import GameSession
from game.ui import input as input_module
from game.ui import render


class SnapshotFactory:
    """用真实 GameSession 取快照，避免手写快照形状与状态机脱节。"""

    @staticmethod
    def explore():
        chapter_map = load_map("chapter1")
        game_session = GameSession(
            chapter_id="chapter1",
            cells=chapter_map.cells,
            players=[PlayerCharacter("玩家1", "战士", 1)],
        )
        return game_session, chapter_map, game_session.snapshot()

    @staticmethod
    def with_players(players):
        chapter_map = load_map("chapter1")
        game_session = GameSession(
            chapter_id="chapter1", cells=chapter_map.cells, players=players
        )
        return game_session, chapter_map, game_session.snapshot()


def tile_center(layout, x, y):
    return (
        layout.map_x + x * layout.tile_size + layout.tile_size // 2,
        layout.map_y + y * layout.tile_size + layout.tile_size // 2,
    )


def panel_row_center(row_rect):
    return (row_rect[0] + 80, row_rect[1] + row_rect[3] // 2)


def test_handle_key_confirms_pending_check():
    """两段式检定中间态：Enter 确认、Esc 放弃、其他按键不产生意图。"""
    chapter_map = load_map("chapter1")
    game_session = GameSession(
        chapter_id="chapter1",
        cells=chapter_map.cells,
        players=[PlayerCharacter("玩家1", "战士", 1, x=5, y=8)],
        event_engine=EventEngine("chapter1"),
    )
    game_session.step({"type": "action", "action": "investigate"})
    view = game_session.snapshot()
    assert view["pending_check"] is not None

    assert input_module.handle_key("enter", view, chapter_map) == {
        "type": "action",
        "action": "confirm_check",
    }
    assert input_module.handle_key("escape", view, chapter_map) == {
        "type": "end_turn"
    }
    assert input_module.handle_key("d", view, chapter_map) is None


def test_click_ignored_while_check_pending():
    """检定待确认时点地图不发 move；点「结束回合」等于放弃检定。"""
    chapter_map = load_map("chapter1")
    game_session = GameSession(
        chapter_id="chapter1",
        cells=chapter_map.cells,
        players=[PlayerCharacter("玩家1", "战士", 1, x=5, y=8)],
        event_engine=EventEngine("chapter1"),
    )
    game_session.step({"type": "action", "action": "investigate"})
    view = game_session.snapshot()
    layout = render.make_layout(chapter_map)
    assert view["pending_check"] is not None

    assert input_module.handle_click(
        (2, 2), view, chapter_map, layout=layout
    ) is None

    rx, ry, rw, rh = layout.end_turn_rect
    center = (rx + rw // 2, ry + rh // 2)
    assert input_module.handle_click(
        center, view, chapter_map, layout=layout
    ) == {"type": "end_turn"}


def test_number_key_casts_self_skill():
    """v1.4：数字键按面板提示顺序施放技能；target_self 条目无需选目标。"""
    chapter_map = load_map("chapter1")
    game_session = GameSession(
        chapter_id="chapter1",
        cells=chapter_map.cells,
        players=[PlayerCharacter("玩家1", "战士", 1, x=1, y=1)],
    )
    view = game_session.snapshot()
    player = render.current_player(view)
    abilities = render.player_abilities(player)
    index = next(
        position
        for position, (_action, entry) in enumerate(abilities)
        if entry["id"] == "second_wind"
    )

    intent = input_module.handle_key(str(index + 1), view, chapter_map)

    assert intent == {"type": "action", "action": "skill",
                      "skill_id": "second_wind"}


def test_number_key_damage_skill_needs_combat():
    """伤害类技能在探索阶段不可用，数字键不产生意图。"""
    chapter_map = load_map("chapter1")
    game_session = GameSession(
        chapter_id="chapter1",
        cells=chapter_map.cells,
        players=[PlayerCharacter("玩家1", "战士", 1, x=1, y=1)],
    )
    view = game_session.snapshot()
    player = render.current_player(view)
    abilities = render.player_abilities(player)
    index = next(
        position
        for position, (_action, entry) in enumerate(abilities)
        if entry["kind"] == "damage"
    )

    assert input_module.handle_key(str(index + 1), view, chapter_map) is None


def test_ability_hint_lists_skills():
    chapter_map = load_map("chapter1")
    game_session = GameSession(
        chapter_id="chapter1",
        cells=chapter_map.cells,
        players=[PlayerCharacter("玩家1", "战士", 1, x=1, y=1)],
    )
    hint = render.ability_hint(game_session.snapshot())
    assert hint.startswith("技能：")
    assert "强力打击" in hint


def test_player_view_exposes_stamina_and_mana():
    """v1.4 资源必须在快照里可见，否则界面无法显示。"""
    game_session = GameSession(
        chapter_id="c",
        cells={(0, 0): Cell()},
        players=[PlayerCharacter("玩家1", "战士", 1)],
    )
    player = game_session.snapshot()["players"][0]
    assert player["stamina"] == player["max_stamina"]
    assert player["mana"] == player["max_mana"]
    assert player["max_stamina"] > 0


def test_click_adjacent_tile_returns_move_intent():
    _, chapter_map, view = SnapshotFactory.explore()
    layout = render.make_layout(chapter_map)

    intent = input_module.handle_click(
        tile_center(layout, 1, 0), view, chapter_map, layout=layout
    )

    assert intent == {"type": "move", "path": [[1, 0]]}


def test_click_non_adjacent_tile_plans_path():
    """远程点击非相邻格子 → BFS 规划路径（不再是 None）。"""
    _, chapter_map, view = SnapshotFactory.explore()
    layout = render.make_layout(chapter_map)

    intent = input_module.handle_click(
        tile_center(layout, 5, 5), view, chapter_map, layout=layout
    )
    assert intent["type"] == "move"
    assert len(intent["path"]) > 1  # 多步路径
    assert intent["path"][-1] == [5, 5]


def test_arrow_and_wasd_keys_move_based_on_current_player():
    _, chapter_map, view = SnapshotFactory.explore()

    assert input_module.handle_key("right", view, chapter_map) == {
        "type": "move",
        "path": [[1, 0]],
    }
    assert input_module.handle_key("D", view, chapter_map) == {
        "type": "move",
        "path": [[1, 0]],
    }
    assert input_module.handle_key("down", view, chapter_map) == {
        "type": "move",
        "path": [[0, 1]],
    }
    assert input_module.handle_key("up", view, chapter_map) is None


def test_e_enter_and_end_turn_button():
    _, chapter_map, view = SnapshotFactory.explore()
    layout = render.make_layout(chapter_map)

    # v1.3：e 只在撤离点 / 调查点上有意义；出生点 (0,0) 两者都不是。
    assert input_module.handle_key("e", view, chapter_map) is None
    assert input_module.handle_key("enter", view, chapter_map) == {
        "type": "end_turn"
    }
    button = layout.end_turn_rect
    click = (button[0] + button[2] // 2, button[1] + button[3] // 2)
    assert input_module.handle_click(click, view, chapter_map, layout=layout) == {
        "type": "end_turn"
    }
    assert input_module.handle_key("x", view, chapter_map) is None


def test_click_teammate_heal_or_revive_but_not_current_player():
    players = [
        PlayerCharacter("玩家1", "战士", 1, x=0, y=0),
        PlayerCharacter("玩家2", "游侠", 2, x=1, y=0),
        PlayerCharacter("玩家3", "法师", 3, x=2, y=0, hp=0),
    ]
    _, chapter_map, view = SnapshotFactory.with_players(players)
    layout = render.make_layout(chapter_map)

    def click_player_row(index):
        return input_module.handle_click(
            panel_row_center(render.player_card_rect(index, layout)),
            view,
            chapter_map,
            layout=layout,
        )

    assert click_player_row(0) is None
    assert click_player_row(1) == {"type": "action", "action": "heal", "target": 2}
    assert click_player_row(2) == {"type": "action", "action": "revive", "target": 3}


def test_click_enemy_row_attacks_in_combat_and_map_clicks_move():
    """战斗阶段：面板点敌人 → attack；地图点空白格 → move（PR #59 v1.1.1）。"""
    chapter_map = load_map("chapter1")
    view = {
        "type": "broadcast",
        "chapter": "chapter1",
        "phase": session.PHASE_COMBAT,
        "side": session.SIDE_PLAYERS,
        "current_seat": 1,
        "outcome": None,
        "players": [
            {
                "seat": 1,
                "name": "玩家1",
                "pos": [0, 0],
                "hp": 24,
                "max_hp": 24,
                "move_points": 3,
                "downed": False,
            }
        ],
        "enemies": [
            {"index": 0, "name": "杂兵", "hp": 8, "max_hp": 8, "boss": False, "down": False, "pos": [3, 0]},
            {"index": 1, "name": "杂兵", "hp": 8, "max_hp": 8, "boss": False, "down": False},
        ],
        "log": [],
    }
    layout = render.make_layout(chapter_map)
    row = render.enemy_row_rect(1, layout)
    click = (row[0] + 80, row[1] + row[3] // 2)

    assert input_module.handle_click(click, view, chapter_map, layout=layout) == {
        "type": "action",
        "action": "attack",
        "target": 1,
    }
    # 战斗阶段点空白格 → move（不再是 None）
    result = input_module.handle_click(
        tile_center(layout, 1, 0), view, chapter_map, layout=layout
    )
    assert result["type"] == "move"
    assert result["path"] == [[1, 0]]
    # 战斗阶段 WASD 也能 move（同 view，move_points=3）
    assert input_module.handle_key("d", view, chapter_map, layout=layout)["type"] == "move"
    assert input_module.handle_key("enter", view, chapter_map) == {
        "type": "end_turn"
    }


def test_input_intents_are_accepted_by_real_session():
    game_session, chapter_map, view = SnapshotFactory.explore()
    intent = input_module.handle_key("right", view, chapter_map)

    result = game_session.step(intent)

    player = game_session.players[0]
    assert (player.x, player.y) == (1, 0)
    assert result["phase"] == session.PHASE_EXPLORE


def test_fifth_enemy_does_not_steal_team_row_click():
    chapter_map = load_map("chapter1")
    enemies = [
        {"index": index, "name": "杂兵", "hp": 8, "max_hp": 8, "boss": False, "down": False}
        for index in range(5)
    ]
    view = {
        "type": "broadcast",
        "chapter": "chapter1",
        "phase": session.PHASE_COMBAT,
        "side": session.SIDE_PLAYERS,
        "current_seat": 1,
        "outcome": None,
        "players": [
            {
                "seat": 1,
                "name": "玩家1",
                "pos": [0, 0],
                "hp": 24,
                "max_hp": 24,
                "move_points": 0,
                "downed": False,
            },
            {
                "seat": 2,
                "name": "玩家2",
                "pos": [1, 0],
                "hp": 14,
                "max_hp": 24,
                "move_points": 0,
                "downed": False,
            },
        ],
        "enemies": enemies,
        "log": [],
    }
    layout = render.layout_for_view(chapter_map, view)
    player_row = render.player_card_rect(1, layout)
    click = (player_row[0] + 80, player_row[1] + player_row[3] // 2)

    assert input_module.handle_click(click, view, chapter_map, layout=layout) == {
        "type": "action",
        "action": "heal",
        "target": 2,
    }


def test_investigate_intent_works_with_real_session():
    from game.event import EventEngine

    chapter_map = load_map("chapter1")
    player = PlayerCharacter("玩家1", "战士", 1, x=8, y=6)
    game_session = GameSession(
        chapter_id="chapter1",
        cells=chapter_map.cells,
        players=[player],
        event_engine=EventEngine("chapter1"),
    )
    view = game_session.snapshot()
    invest = input_module.handle_key("e", view, chapter_map)
    assert invest == {"type": "action", "action": "investigate"}

    result = game_session.step(invest)

    assert result["phase"] == session.PHASE_COMBAT
    assert input_module.handle_key("e", result, chapter_map) is None


def test_explore_end_turn_intent_works_with_real_session():
    players = [
        PlayerCharacter("玩家1", "战士", 1),
        PlayerCharacter("玩家2", "游侠", 2),
    ]
    chapter_map = load_map("chapter1")
    game_session = GameSession(
        chapter_id="chapter1", cells=chapter_map.cells, players=players
    )
    end = input_module.handle_key("enter", game_session.snapshot(), chapter_map)

    result = game_session.step(end)

    assert result["phase"] == session.PHASE_EXPLORE
    assert game_session.current_seat == 2


def test_click_enemy_row_and_map_tile_apply_same_reachability():
    chapter_map = load_map("chapter1")
    view = combat_view(
        player_range=1,
        enemies=[
            {
                "index": 0,
                "name": "射手",
                "hp": 6,
                "max_hp": 6,
                "boss": False,
                "down": False,
                "pos": [3, 0],
                "range": 3,
                "move_points": 3,
            }
        ],
    )
    layout = render.layout_for_view(chapter_map, view)
    row = render.enemy_row_rect(0, layout)

    panel_intent = input_module.handle_click(
        (row[0] + 80, row[1] + row[3] // 2), view, chapter_map, layout=layout
    )
    map_intent = input_module.handle_click(
        tile_center(layout, 3, 0), view, chapter_map, layout=layout
    )

    assert panel_intent is None
    assert map_intent is None


def test_click_down_enemy_row_returns_none():
    chapter_map = load_map("chapter1")
    view = combat_view(
        enemies=[
            {
                "index": 0,
                "name": "杂兵",
                "hp": 0,
                "max_hp": 8,
                "boss": False,
                "down": True,
                "pos": [1, 0],
                "range": 1,
                "move_points": 0,
            }
        ]
    )
    layout = render.layout_for_view(chapter_map, view)
    row = render.enemy_row_rect(0, layout)

    assert (
        input_module.handle_click(
            (row[0] + 80, row[1] + row[3] // 2), view, chapter_map, layout=layout
        )
        is None
    )


def test_combat_attack_and_heal_intents_work_with_real_session():
    import random

    from game.combat import CombatResolver

    players = [
        PlayerCharacter("玩家1", "战士", 1, x=0, y=0),
        PlayerCharacter("玩家2", "游侠", 2, x=1, y=0),
    ]
    chapter_map = load_map("chapter1")
    game_session = GameSession(
        chapter_id="chapter1",
        cells=chapter_map.cells,
        players=players,
        resolver=CombatResolver(random.Random(7)),
    )
    game_session.enemies = [
        session.EnemyState(name="杂兵", hp=8, max_hp=8)
    ]
    game_session.phase = session.PHASE_COMBAT
    view = game_session.snapshot()
    layout = render.make_layout(chapter_map)

    row = render.enemy_row_rect(0, layout)
    attack = input_module.handle_click(
        (row[0] + 80, row[1] + row[3] // 2), view, chapter_map, layout=layout
    )
    assert attack == {"type": "action", "action": "attack", "target": 0}
    game_session.step(attack)
    assert game_session.enemies[0].hp <= 8
    game_session.step({"type": "end_turn"})

    players[0].take_damage(5)   # 目标掉血，治疗才有效（满血属无效施放）
    player_row = render.player_card_rect(0, layout)
    heal = input_module.handle_click(
        (player_row[0] + 80, player_row[1] + player_row[3] // 2),
        game_session.snapshot(),
        chapter_map,
        layout=layout,
    )
    assert heal == {"type": "action", "action": "heal", "target": 1}
    game_session.step(heal)

def test_welcome_snapshot_from_online_style_session_works():
    game_session = build_local_session("chapter1", 2)
    view = game_session.snapshot()
    chapter_map = load_map(view["chapter"])

    assert input_module.handle_key("down", view, chapter_map) is not None


# ---- v1.1：your_seat 门控 / 地图敌人格点击 / 大厅交互（issue #47）----


def combat_view(current_seat=1, player_pos=(0, 0), player_range=1, enemies=None):
    return {
        "type": "broadcast",
        "chapter": "chapter1",
        "phase": session.PHASE_COMBAT,
        "side": session.SIDE_PLAYERS,
        "current_seat": current_seat,
        "outcome": None,
        "players": [
            {
                "seat": 1,
                "name": "玩家1",
                "pos": list(player_pos),
                "hp": 24,
                "max_hp": 24,
                "move_points": 0,
                "downed": False,
                "range": player_range,
            },
            {
                "seat": 2,
                "name": "玩家2",
                "pos": [1, 0],
                "hp": 20,
                "max_hp": 24,
                "move_points": 0,
                "downed": False,
                "range": 1,
            },
        ],
        "enemies": enemies or [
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
        ],
        "log": [],
    }


def test_click_enemy_tile_on_map_matches_panel_attack():
    chapter_map = load_map("chapter1")
    view = combat_view()
    layout = render.layout_for_view(chapter_map, view)

    map_intent = input_module.handle_click(
        tile_center(layout, 1, 0), view, chapter_map, layout=layout
    )
    panel_row = render.enemy_row_rect(0, layout)
    panel_intent = input_module.handle_click(
        (panel_row[0] + 80, panel_row[1] + panel_row[3] // 2),
        view,
        chapter_map,
        layout=layout,
    )

    assert map_intent == {"type": "action", "action": "attack", "target": 0}
    assert map_intent == panel_intent


def test_click_unreachable_enemy_tile_returns_none():
    chapter_map = load_map("chapter1")
    view = combat_view(
        player_range=1,
        enemies=[
            {
                "index": 0,
                "name": "射手",
                "hp": 6,
                "max_hp": 6,
                "boss": False,
                "down": False,
                "pos": [3, 0],
                "range": 3,
                "move_points": 3,
            }
        ],
    )
    layout = render.layout_for_view(chapter_map, view)

    assert (
        input_module.handle_click(
            tile_center(layout, 3, 0), view, chapter_map, layout=layout
        )
        is None
    )


def test_click_blocked_line_of_sight_enemy_tile_returns_none():
    chapter_map = load_map("chapter1")
    # (2,0)、(3,0) 是阻挡地形，玩家 (0,0) 与敌人 (5,0) 之间没有视线。
    view = combat_view(
        player_range=5,
        enemies=[
            {
                "index": 0,
                "name": "射手",
                "hp": 6,
                "max_hp": 6,
                "boss": False,
                "down": False,
                "pos": [5, 0],
                "range": 3,
                "move_points": 3,
            }
        ],
    )
    layout = render.layout_for_view(chapter_map, view)

    assert (
        input_module.handle_click(
            tile_center(layout, 5, 0), view, chapter_map, layout=layout
        )
        is None
    )


def test_your_seat_blocks_intents_when_not_current_seat():
    chapter_map = load_map("chapter1")
    view = combat_view(current_seat=1)
    layout = render.layout_for_view(chapter_map, view)

    assert (
        input_module.handle_click(
            tile_center(layout, 1, 0), view, chapter_map, layout=layout, your_seat=2
        )
        is None
    )
    assert (
        input_module.handle_key("enter", view, chapter_map, your_seat=2) is None
    )
    # 当前 seat 自己的输入不受影响。
    assert (
        input_module.handle_key("enter", view, chapter_map, your_seat=1)
        == {"type": "end_turn"}
    )


def test_lobby_prepare_click_toggles_prepare_state_for_non_host():
    lobby = {
        "type": "lobby",
        "capacity": 2,
        "started": False,
        "can_start": False,
        "seats": [
            {"seat": 1, "occupied": True, "ready": True},
            {"seat": 2, "occupied": True, "ready": False},
        ],
    }
    layout = render.make_lobby_layout(2)
    click = (
        layout.prepare_rect[0] + layout.prepare_rect[2] // 2,
        layout.prepare_rect[1] + layout.prepare_rect[3] // 2,
    )

    assert input_module.handle_lobby_click(
        click, lobby, layout=layout, your_seat=2
    ) == {"type": "ready", "ready": True}
    # Host 始终准备，不能取消。
    assert input_module.handle_lobby_click(
        click, lobby, layout=layout, your_seat=1
    ) is None


def test_lobby_host_start_requires_can_start_and_host_seat():
    lobby = {
        "type": "lobby",
        "capacity": 2,
        "started": False,
        "can_start": True,
        "seats": [
            {"seat": 1, "occupied": True, "ready": True},
            {"seat": 2, "occupied": True, "ready": True},
        ],
    }
    layout = render.make_lobby_layout(2)
    start = (
        layout.start_rect[0] + layout.start_rect[2] // 2,
        layout.start_rect[1] + layout.start_rect[3] // 2,
    )

    assert input_module.handle_lobby_click(
        start, lobby, layout=layout, your_seat=1
    ) == {"type": "start"}
    # 同一位置对非 Host 是「准备 / 取消」按钮：不会开始。
    assert input_module.handle_lobby_click(
        start, lobby, layout=layout, your_seat=2
    ) != {"type": "start"}
    lobby["can_start"] = False
    assert input_module.handle_lobby_click(
        start, lobby, layout=layout, your_seat=1
    ) is None


# ---- v1.3：撤离点上的 e 键 ----


def explore_view(pos):
    """真实（旧版）快照基础上只移动当前玩家，避免手写快照形状。"""
    _, chapter_map, view = SnapshotFactory.explore()
    view["players"][0]["pos"] = list(pos)
    return chapter_map, view


def evacuated_player(seat, name, pos=None):
    """v1.3 快照里可能的已撤离玩家：evacuated=True 且 pos=None（或旧坐标）。"""
    return {
        "seat": seat,
        "name": name,
        "pos": list(pos) if pos is not None else None,
        "hp": 10,
        "max_hp": 24,
        "move_points": 0,
        "downed": False,
        "evacuated": True,
        "range": 1,
    }


def test_e_on_exit_point_returns_evacuate_intent():
    chapter_map, view = explore_view((12, 1))

    assert input_module.handle_key("e", view, chapter_map) == {
        "type": "action",
        "action": "evacuate",
    }


def test_e_on_event_tile_returns_investigate_intent():
    chapter_map, view = explore_view((8, 6))

    assert input_module.handle_key("e", view, chapter_map) == {
        "type": "action",
        "action": "investigate",
    }


def test_e_on_plain_tile_returns_none():
    chapter_map, view = explore_view((2, 2))

    assert input_module.handle_key("e", view, chapter_map) is None


def test_evacuate_wins_when_tile_is_both_exit_and_event():
    """撤离点优先于调查（撤离点格按 GLOSSARY 永远不带调查点，这里只锁优先级）。"""
    from game.board import Cell, MARKER_EXIT

    chapter_map, view = explore_view((12, 1))
    chapter_map.cells[(12, 1)] = Cell(event_id="E_TEST", markers=(MARKER_EXIT,))

    assert input_module.handle_key("e", view, chapter_map) == {
        "type": "action",
        "action": "evacuate",
    }


def test_evacuated_player_does_not_block_bfs_and_is_not_a_heal_target():
    chapter_map, view = explore_view((0, 0))
    # 已撤离玩家即使快照还留着旧坐标，也不占格（这里旧坐标 (2,1) 是可达目标格）。
    view["players"].append(evacuated_player(2, "玩家2", pos=(2, 1)))
    layout = render.layout_for_view(chapter_map, view)

    intent = input_module.handle_click(
        tile_center(layout, 2, 1), view, chapter_map, layout=layout
    )
    assert intent is not None and intent["type"] == "move"
    assert intent["path"][-1] == [2, 1]

    # 已撤离玩家不能被选为治疗 / 复活目标。
    row2 = render.player_card_rect(1, layout)
    assert (
        input_module.handle_click(
            (row2[0] + 80, row2[1] + row2[3] // 2),
            view,
            chapter_map,
            layout=layout,
            your_seat=1,
        )
        is None
    )


def test_snapshot_with_evacuated_player_pos_none_routes_input():
    """真实 v1.3 快照：已撤离玩家 pos=None，输入层不崩（渲染用例在 test_render）。"""
    chapter_map, view = explore_view((12, 1))
    view["players"].append(evacuated_player(2, "玩家2", pos=None))

    assert input_module.handle_key("e", view, chapter_map) == {
        "type": "action",
        "action": "evacuate",
    }
    layout = render.layout_for_view(chapter_map, view)
    assert input_module.handle_click(
        tile_center(layout, 1, 1), view, chapter_map, layout=layout
    ) is not None
