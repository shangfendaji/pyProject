"""本地单机入口测试（issue #9）：--single 启动、输入/渲染驱动同一状态机。

不需要网络与图形环境：输入用脚本化列表，渲染写进内存列表；
战斗结算与事件引擎用桩注入，状态机本身用真实 GameSession。
"""

import pytest

from game import board, config
from game import main as main_module
from game import session as session_module
from game.character import PlayerCharacter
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
    assert session.phase == session_module.PHASE_OVER
    assert session.outcome == session_module.OUTCOME_WIN
    assert any(session_module.PHASE_COMBAT in line for line in output)
    assert any("对局结束：胜利" in line for line in output)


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


def test_main_without_single_flag_prints_usage(capsys):
    assert main_module.main([]) == 1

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
