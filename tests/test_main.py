"""本地单机入口测试（issue #9）：--single 启动、输入/渲染驱动同一状态机。

不需要网络与图形环境：输入用脚本化列表，渲染写进内存列表；
战斗结算与事件引擎用桩注入，状态机本身用真实 GameSession。
"""

import pytest

from game import board, config
from game import main as main_module
from game import menu as menu_module
from game import session as session_module
from game.character import PlayerCharacter
from game.combat import CombatResolver
from game.event import EventResult
from game.session import GameSession


def make_cells(width=3, height=3):
    return {
        (x, y): session_module.Cell()
        for x in range(width)
        for y in range(height)
    }


def make_player(seat, x=0, y=0):
    return PlayerCharacter(f"玩家{seat}", "战士", seat, x=x, y=y)


class FakeEventEngine:
    """假事件引擎：签名与 game.event.EventEngine.run 一致（keyword-only）。"""

    def __init__(self, results=None):
        self.results = results or {}
        self.calls = []

    def run(self, event_id, *, trigger=None, party=None, consumed=None):
        self.calls.append(event_id)
        result = self.results.get(event_id) or EventResult(
            event_id=event_id, title=event_id, kind="reward", message=f"{event_id} 已结算"
        )
        if consumed is not None and result.consumed:
            consumed.add(event_id)
        return result


class ScriptedResolver:
    """脚本化战斗结算：按 effect 落地血量变化，证明主循环只编排不结算。"""

    def __init__(self, effect=None):
        self.calls = []
        self.effect = effect

    def resolve(self, action, actor, target):
        self.calls.append(action)
        detail = {"log": []}
        if self.effect is not None:
            detail.update(self.effect(action, actor, target) or {})
        return detail


def run_script(session, commands):
    """用脚本化输入驱动单机主循环，返回渲染输出行列表。"""
    lines = list(commands)
    output = []
    main_module.run_single(
        session,
        read=lambda: lines.pop(0) if lines else None,
        write=output.append,
    )
    return output


def test_parse_intent_maps_console_commands():
    assert main_module.parse_intent("move 1 2") == {
        "type": "move",
        "path": [[1, 2]],
    }
    assert main_module.parse_intent("investigate") == {
        "type": "action",
        "action": "investigate",
    }
    assert main_module.parse_intent("attack 0") == {
        "type": "action",
        "action": "attack",
        "target": 0,
    }
    assert main_module.parse_intent("end") == {"type": "end_turn"}
    assert main_module.parse_intent("confirm") == {
        "type": "action",
        "action": "confirm_check",
    }
    assert main_module.parse_intent("skill power_strike 0") == {
        "type": "action",
        "action": "skill",
        "skill_id": "power_strike",
        "target": 0,
        "target_seat": 0,
    }
    assert main_module.parse_intent("spell fire_bolt") == {
        "type": "action",
        "action": "spell",
        "spell_id": "fire_bolt",
    }


def test_parse_intent_rejects_unknown_and_malformed_commands():
    for command in ("", "fly", "move 1", "move x 0", "attack", "attack x"):
        assert main_module.parse_intent(command) is None
    assert main_module.parse_intent("quit") == main_module.QUIT


def test_run_single_renders_initial_state_and_stops_on_quit():
    session = GameSession(
        chapter_id="chapter1", cells=make_cells(), players=[make_player(1)]
    )

    output = run_script(session, ["quit"])

    assert any("单机模式" in line for line in output)
    assert any(session_module.PHASE_EXPLORE in line for line in output)
    assert any("玩家1" in line for line in output)
    assert session.phase == session_module.PHASE_EXPLORE


def test_run_single_stops_at_end_of_input():
    session = GameSession(
        chapter_id="chapter1", cells=make_cells(), players=[make_player(1)]
    )

    output = run_script(session, [])

    assert output
    assert session.phase == session_module.PHASE_EXPLORE


def test_run_single_reports_illegal_intent_and_keeps_playing():
    player = make_player(1)
    session = GameSession(
        chapter_id="chapter1", cells=make_cells(), players=[player]
    )

    output = run_script(session, ["move 9 9", "end"])

    assert any(line.startswith("非法操作") for line in output)
    assert (player.x, player.y) == (0, 0)


def test_run_single_rejects_attack_outside_combat_phase():
    session = GameSession(
        chapter_id="chapter1", cells=make_cells(), players=[make_player(1)]
    )

    output = run_script(session, ["attack 1", "quit"])

    assert any("非法操作：探索阶段不能攻击" in line for line in output)
    assert session.phase == session_module.PHASE_EXPLORE


def test_render_view_tolerates_missing_log():
    output = []

    main_module.render_view(
        {"phase": session_module.PHASE_EXPLORE, "players": []}, output.append
    )

    assert output == [f"—— {session_module.PHASE_EXPLORE} ——"]


def over_view(outcome, next_chapter):
    """结束阶段的快照骨架：只含 render_view 读取的字段。"""
    return {
        "phase": session_module.PHASE_OVER,
        "outcome": outcome,
        "next_chapter": next_chapter,
        "players": [],
    }


def test_render_view_shows_clear_message_when_victory_ends_single_map():
    output = []

    main_module.render_view(
        over_view(session_module.OUTCOME_WIN, None), output.append
    )

    assert output[-1] == "对局结束：胜利（通关）"


def test_render_view_mentions_next_chapter_without_loading_map():
    output = []

    main_module.render_view(
        over_view(session_module.OUTCOME_WIN, "chapter2"), output.append
    )

    assert output[-1] == "对局结束：胜利（即将进入下一章：chapter2）"


def test_render_view_ignores_next_chapter_when_defeated():
    output = []

    main_module.render_view(
        over_view(session_module.OUTCOME_LOSE, "chapter2"), output.append
    )

    assert output[-1] == "对局结束：失败"


def test_run_single_plays_explore_combat_and_victory():
    cells = make_cells()
    cells[(1, 0)] = session_module.Cell(event_id="ambush-01")
    engine = FakeEventEngine(
        {
            "ambush-01": EventResult(
                event_id="ambush-01",
                title="伏击",
                kind="combat",
                spawn_request={"enemies": ["Boss"]},
            )
        }
    )

    def effect(action, actor, target):
        if action == "attack":
            target.hp = 0
        return None

    session = GameSession(
        chapter_id="chapter1",
        cells=cells,
        players=[make_player(1)],
        event_engine=engine,
        resolver=ScriptedResolver(effect),
    )

    output = run_script(session, ["move 1 0", "investigate", "attack 0"])

    assert engine.calls == ["ambush-01"]
    # v1.3: 击败 Boss + 清完敌人 → 回 EXPLORE 等待撤离
    assert session.phase == session_module.PHASE_EXPLORE
    assert session.outcome is None
    assert session.boss_defeated is True
    assert any(session_module.PHASE_COMBAT in line for line in output)


def test_build_players_uses_seat_order_roles():
    players = main_module.build_players(3)

    assert [(p.seat, p.role) for p in players] == [
        (1, "战士"),
        (2, "游侠"),
        (3, "法师"),
    ]
    with pytest.raises(ValueError):
        main_module.build_players(0)
    with pytest.raises(ValueError):
        main_module.build_players(5)


def test_build_local_session_uses_real_map_and_spawns():
    session = main_module.build_local_session("chapter1", 2)
    chapter_map = board.load_map("chapter1")

    assert session.chapter_id == "chapter1"
    assert [player.seat for player in session.players] == [1, 2]
    assert session.cells.keys() == chapter_map.cells.keys()
    assert session.cells[(8, 6)].event_id == "E_003"
    # 真实地图包含阻挡与困难地形，不再全是可通行格。
    assert any(
        cell.terrain == config.TERRAIN_BLOCKED for cell in session.cells.values()
    )
    assert any(
        cell.terrain == config.TERRAIN_DIFFICULT for cell in session.cells.values()
    )
    assert [
        (player.x, player.y) for player in session.players
    ] == chapter_map.spawn_points[:2]


def test_build_local_session_rejects_more_players_than_spawns():
    chapter_map = board.load_map("chapter1")
    chapter_map.spawn_points = chapter_map.spawn_points[:1]

    with pytest.raises(ValueError):
        main_module.build_local_session("chapter1", 2, chapter_map=chapter_map)


def test_main_console_without_mode_prints_usage(capsys):
    assert main_module.main(["--console"]) == 1

    assert "--single" in capsys.readouterr().out


def test_main_single_console_starts_a_local_game(capsys, monkeypatch):
    def eof(prompt):
        raise EOFError

    monkeypatch.setattr("builtins.input", eof)

    assert main_module.main(["--single", "--console", "--players", "1"]) == 0

    output = capsys.readouterr().out
    assert "单机模式" in output
    assert session_module.PHASE_EXPLORE in output


def test_main_single_launches_ui_by_default(monkeypatch):
    launched = {}

    def fake_run_ui(controller):
        launched["controller"] = controller

    monkeypatch.setattr(main_module, "run_ui", fake_run_ui)

    assert main_module.main(["--single", "--players", "1"]) == 0

    controller = launched["controller"]
    assert isinstance(controller, main_module.LocalController)
    assert controller.view["phase"] == session_module.PHASE_EXPLORE
    assert controller.chapter_map.chapter_id == "chapter1"


def test_main_reports_board_error_for_unknown_chapter(capsys):
    assert main_module.main(["--single", "--chapter", "chapter404"]) == 1

    assert "无法启动对局" in capsys.readouterr().out


def test_local_controller_reports_out_of_range_attack_as_illegal_notice():
    cells = make_cells(5, 1)
    hero = PlayerCharacter("玩家1", "战士", 1, weapon="长剑", x=0, y=0)
    session = GameSession(
        chapter_id="chapter1",
        cells=cells,
        players=[hero],
        resolver=CombatResolver(),
    )
    session.phase = session_module.PHASE_COMBAT
    session.active_side = session_module.SIDE_PLAYERS
    session.current_seat = hero.seat
    session.move_points.clear()
    session.enemies = [
        session_module.EnemyState("射手", 6, 6, x=4, y=0, move_points=3)
    ]
    controller = main_module.LocalController(session, {})
    before = controller.view

    controller.dispatch({"type": "action", "action": "attack", "target": 0})

    assert controller.notice.startswith("非法操作：")
    assert "不在射程内" in controller.notice
    assert controller.view is before
    assert controller.view["current_seat"] == hero.seat
    assert controller.view["enemies"][0]["hp"] == 6


# ---- 主菜单入口接线（issue #41）----


def menu_action(kind, **kwargs):
    return menu_module.MenuAction(kind, **kwargs)


def test_main_without_args_opens_menu_and_starts_single(monkeypatch):
    launched = {}
    monkeypatch.setattr(
        main_module,
        "run_menu",
        lambda **kwargs: menu_action(menu_module.ACTION_SINGLE, players=1),
    )
    monkeypatch.setattr(
        main_module,
        "run_ui",
        lambda controller: launched.setdefault("controller", controller),
    )

    assert main_module.main([]) == 0

    controller = launched["controller"]
    assert isinstance(controller, main_module.LocalController)
    assert len(controller.view["players"]) == 1
    assert controller.view["phase"] == session_module.PHASE_EXPLORE


def test_main_menu_host_flow_reuses_host_game(monkeypatch):
    called = {}

    def fake_host_game(port, **kwargs):
        called["port"] = port
        called.update(kwargs)
        return True

    monkeypatch.setattr(
        main_module,
        "run_menu",
        lambda **kwargs: menu_action(
            menu_module.ACTION_HOST, players=3, port=9100
        ),
    )
    monkeypatch.setattr(main_module, "host_game", fake_host_game)

    assert main_module.main([]) == 0

    assert called["port"] == 9100
    assert called["player_count"] == 3
    assert called["console"] is False


def test_main_menu_join_flow_reuses_online_ui(monkeypatch):
    called = {}

    def fake_run_online_ui(address, chapter_map, **kwargs):
        called["address"] = address
        called["chapter_map"] = chapter_map
        return True

    monkeypatch.setattr(
        main_module,
        "run_menu",
        lambda **kwargs: menu_action(
            menu_module.ACTION_JOIN, host="192.168.1.5", port=9000
        ),
    )
    monkeypatch.setattr(main_module, "run_online_ui", fake_run_online_ui)

    assert main_module.main([]) == 0

    assert called["address"] == ("192.168.1.5", 9000)
    assert called["chapter_map"].chapter_id == "chapter1"


def test_main_menu_join_failure_reopens_menu_with_error(monkeypatch):
    actions = iter(
        [menu_action(menu_module.ACTION_JOIN, host="127.0.0.1"), None]
    )
    seen_errors = []

    def fake_run_menu(**kwargs):
        seen_errors.append(kwargs.get("error"))
        return next(actions)

    def fake_run_online_ui(address, chapter_map, *, error_sink=None, **kwargs):
        error_sink.append("连接 Host 失败：[WinError 10061] 目标计算机积极拒绝")
        return False

    monkeypatch.setattr(main_module, "run_menu", fake_run_menu)
    monkeypatch.setattr(main_module, "run_online_ui", fake_run_online_ui)

    # 首次失败后应重开菜单（第二次返回 None = 关窗），而不是直接退进程。
    assert main_module.main([]) == 0

    assert seen_errors[0] is None
    assert "连接 Host 失败" in seen_errors[1]


def test_main_menu_host_failure_reopens_menu_with_error(monkeypatch):
    actions = iter(
        [menu_action(menu_module.ACTION_HOST, port=8765), None]
    )
    seen_errors = []

    def fake_run_menu(**kwargs):
        seen_errors.append(kwargs.get("error"))
        return next(actions)

    def fake_host_game(port, *, error_sink=None, **kwargs):
        error_sink.append(f"无法在端口 {port} 开房：端口被占用")
        return False

    monkeypatch.setattr(main_module, "run_menu", fake_run_menu)
    monkeypatch.setattr(main_module, "host_game", fake_host_game)

    assert main_module.main([]) == 0

    assert seen_errors[0] is None
    assert "无法在端口 8765 开房" in seen_errors[1]


def test_main_menu_launch_error_reopens_menu_instead_of_exiting(monkeypatch):
    actions = iter(
        [menu_action(menu_module.ACTION_SINGLE, players=1), None]
    )
    seen_errors = []

    def fake_run_menu(**kwargs):
        seen_errors.append(kwargs.get("error"))
        return next(actions)

    def broken_load_map(chapter):
        raise ValueError("缺少地图文件")

    monkeypatch.setattr(main_module, "run_menu", fake_run_menu)
    monkeypatch.setattr(main_module.board, "load_map", broken_load_map)

    assert main_module.main([]) == 0

    assert seen_errors[0] is None
    assert "无法启动对局：缺少地图文件" in seen_errors[1]


def test_run_online_ui_connect_failure_fills_error_sink():
    """真实 run_online_ui：连不上 Host 时把原因写进 error_sink。"""
    sink = []

    ok = main_module.run_online_ui(
        ("127.0.0.1", 1), main_module.board.load_map("chapter1"), error_sink=sink
    )

    assert ok is False
    assert len(sink) == 1
    assert "连接 Host 失败" in sink[0]


def test_host_game_port_taken_fills_error_sink(monkeypatch):
    """真实 host_game：端口被占时把原因写进 error_sink。"""

    class BusyServer:
        def __init__(self, *args, **kwargs):
            pass

        def start(self):
            raise OSError("端口被占用")

    monkeypatch.setattr(main_module, "Server", BusyServer)
    sink = []

    assert main_module.host_game(8765, error_sink=sink) is False

    assert len(sink) == 1
    assert "无法在端口 8765 开房" in sink[0]


def test_main_menu_closed_without_choice_exits_cleanly(monkeypatch):
    monkeypatch.setattr(main_module, "run_menu", lambda **kwargs: None)
    monkeypatch.setattr(
        main_module,
        "run_ui",
        lambda *args, **kwargs: pytest.fail("菜单直接关闭时不应启动对局"),
    )

    assert main_module.main([]) == 0


# ---- v1.1：大厅 ready / start 顶层消息接线（issue #47）----


class RecordingClient:
    def __init__(self, *args, **kwargs):
        self.intents = []
        self.prepare_flags = []
        self.starts = 0

    def connect(self, claim_token=None):
        pass

    def send_intent(self, intent):
        self.intents.append(intent)

    def send_ready(self, ready=True):
        self.prepare_flags.append(ready)

    def send_start(self):
        self.starts += 1

    def close(self):
        pass


def test_remote_dispatch_sends_prepare_and_start_as_top_level_messages():
    controller = main_module.RemoteController(board.load_map("chapter1"))
    client = RecordingClient()
    controller.client = client

    controller.dispatch({"type": "ready", "ready": True})
    controller.dispatch({"type": "ready", "ready": False})
    controller.dispatch({"type": "start"})
    controller.dispatch({"type": "action", "action": "end_turn"})

    assert client.prepare_flags == [True, False]
    assert client.starts == 1
    assert client.intents == [{"type": "action", "action": "end_turn"}]


def test_remote_on_started_marks_lobby_started_and_keeps_seat():
    controller = main_module.RemoteController(board.load_map("chapter1"))
    controller.seat = 2
    controller.lobby_view = {
        "type": "lobby",
        "capacity": 2,
        "started": False,
        "can_start": True,
        "seats": [{"seat": 1, "occupied": True, "ready": True}],
    }

    controller.on_broadcast({"type": "started", "seats": [1, 2]})

    assert controller.lobby_view["started"] is True
    assert controller.seat == 2
    assert controller.notice == "对局开始"


# ---- 结束页 to_menu：launch_action 透传 + main() 菜单循环重开 ----


def test_launch_action_passes_through_to_menu(monkeypatch):
    """run_ui 返回 "to_menu" 时，launch_action 也返回 "to_menu"（不是 0）。"""

    def fake_run_ui(controller):
        return "to_menu"

    monkeypatch.setattr(main_module, "run_ui", fake_run_ui)

    result = main_module.launch_action(menu_action(menu_module.ACTION_SINGLE, players=1))

    assert result == "to_menu"


def test_main_menu_loop_continues_on_to_menu_then_exits(monkeypatch):
    """main() 菜单循环：launch_action 返回 "to_menu" → continue 重开菜单；
    第二次 launch_action 返回 0 → 正常退出。
    """
    menu_calls = []
    launch_calls = []

    def fake_run_menu(**kwargs):
        menu_calls.append(kwargs)
        return menu_action(menu_module.ACTION_SINGLE, players=1)

    def fake_launch_action(action, chapter=main_module.DEFAULT_CHAPTER, error_sink=None):
        launch_calls.append((action, chapter))
        if len(launch_calls) == 1:
            return "to_menu"  # 第一次：对局结束选 "返回主菜单"
        return 0  # 第二次：正常关窗

    monkeypatch.setattr(main_module, "run_menu", fake_run_menu)
    monkeypatch.setattr(main_module, "launch_action", fake_launch_action)

    code = main_module.main([])

    # run_menu 被调用了 2 次（第一次开局 → to_menu 重开 → 第二次开局 → 正常关窗）
    assert len(menu_calls) == 2
    # 第二次菜单不应显示错误（to_menu 不是启动失败）
    assert menu_calls[1].get("error") is None
    # launch_action 被调用了两次（第二次返回 0 → main 正常 return）
    assert len(launch_calls) == 2
    assert code == 0
