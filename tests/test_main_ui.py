"""pygame 主循环与控制器测试（issue #11：接入真实 board / ui）。

SDL 用 dummy 驱动、事件用脚本化列表注入，因此无需真实显示器；地图与状态机
都是真实模块，验证「键鼠 → 意图 → 同一个 GameSession」这条链路。
"""

import pytest

from game import board
from game import main as main_module
from game import menu as menu_module
from game import session as session_module
from game.character import PlayerCharacter
from game.event import EventEngine
from game.session import GameSession

pygame = pytest.importorskip("pygame")


@pytest.fixture(autouse=True)
def dummy_video(monkeypatch):
    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")


def scripted_pump(batches):
    """按顺序吐出脚本化事件批次，之后一直返回空批次。"""
    iterator = iter(batches)
    return lambda: next(iterator, [])


def test_run_ui_moves_current_player_with_keyboard():
    chapter_map = board.load_map("chapter1")
    session = main_module.build_local_session("chapter1", 1, chapter_map=chapter_map)
    controller = main_module.LocalController(session, chapter_map)
    pump = scripted_pump(
        [
            [pygame.event.Event(pygame.KEYDOWN, key=pygame.K_d)],
            [pygame.event.Event(pygame.QUIT)],
        ]
    )

    main_module.run_ui(controller, pump=pump, frames=10)

    player = session.players[0]
    assert (player.x, player.y) == (1, 0)
    assert controller.view["players"][0]["pos"] == [1, 0]


def test_run_ui_shows_illegal_action_notice_and_keeps_running():
    chapter_map = board.load_map("chapter1")
    session = main_module.build_local_session("chapter1", 1, chapter_map=chapter_map)
    # 让玩家贴在阻挡地形左边，按方向键走进去会被状态机拒绝、产生「非法操作」提示。
    session.players[0].x, session.players[0].y = 1, 0
    assert chapter_map.cell_at(2, 0).terrain == main_module.config.TERRAIN_BLOCKED
    controller = main_module.LocalController(session, chapter_map)
    pump = scripted_pump(
        [
            [pygame.event.Event(pygame.KEYDOWN, key=pygame.K_d)],
            [pygame.event.Event(pygame.QUIT)],
        ]
    )

    main_module.run_ui(controller, pump=pump, frames=10)

    assert controller.notice.startswith("非法操作")
    assert (session.players[0].x, session.players[0].y) == (1, 0)


def test_run_ui_click_ends_turn():
    chapter_map = board.load_map("chapter1")
    session = main_module.build_local_session("chapter1", 2, chapter_map=chapter_map)
    controller = main_module.LocalController(session, chapter_map)
    layout = main_module.ui_render.layout_for_view(chapter_map, controller.view)
    button_x = layout.end_turn_rect[0] + 4
    button_y = layout.end_turn_rect[1] + 4
    pump = scripted_pump(
        [
            [
                pygame.event.Event(
                    pygame.MOUSEBUTTONDOWN, button=1, pos=(button_x, button_y)
                )
            ],
            [pygame.event.Event(pygame.QUIT)],
        ]
    )

    main_module.run_ui(controller, pump=pump, frames=10)

    assert session.current_seat == 2


def test_remote_controller_uses_broadcast_and_reloads_map(monkeypatch):
    chapter_map = board.load_map("chapter1")
    session = main_module.build_local_session("chapter1", 1, chapter_map=chapter_map)
    view = session.snapshot()
    controller = main_module.RemoteController(chapter_map)

    assert controller.view is None
    controller.on_broadcast(view)
    assert controller.view["phase"] == session_module.PHASE_EXPLORE
    assert controller.notice == ""

    controller.on_broadcast({"type": "error", "message": "房间已满"})
    assert controller.notice == "Host 提示：房间已满"

    reloaded = board.load_map("chapter1")
    monkeypatch.setattr(main_module.board, "load_map", lambda chapter: reloaded)
    controller.on_broadcast(dict(view, chapter="chapter9"))
    assert controller.chapter_map is reloaded


def test_remote_controller_reports_bad_chapter_map(monkeypatch):
    controller = main_module.RemoteController(board.load_map("chapter1"))
    view = {
        "phase": session_module.PHASE_EXPLORE,
        "players": [],
        "enemies": [],
        "log": [],
        "chapter": "chapter404",
    }

    def boom(chapter):
        raise board.BoardError(f"地图文件不存在：{chapter}")

    monkeypatch.setattr(main_module.board, "load_map", boom)

    controller.on_broadcast(view)

    assert controller.view is None
    assert controller.notice.startswith("无法加载地图")


def test_run_ui_stops_sending_input_after_disconnect():
    chapter_map = board.load_map("chapter1")
    session = main_module.build_local_session("chapter1", 1, chapter_map=chapter_map)
    created = {}

    class FakeClient:
        def __init__(self, host, port, *, on_broadcast=None, on_disconnect=None):
            self.sent = []
            created["client"] = self

        def connect(self, claim_token=None, name=None):
            pass

        def send_intent(self, intent):
            self.sent.append(intent)

        def close(self):
            pass

    controller = main_module.RemoteController(chapter_map)
    controller.connect(("127.0.0.1", 1), client_factory=FakeClient)
    controller.on_broadcast(session.snapshot())
    controller.on_disconnect("连接被重置")
    pump = scripted_pump([[pygame.event.Event(pygame.KEYDOWN, key=pygame.K_d)]])

    main_module.run_ui(controller, pump=pump, frames=2)

    assert controller.finished is True
    assert "连接断开" in controller.notice
    assert created["client"].sent == []


def test_run_online_ui_connects_with_injected_client(capsys):
    chapter_map = board.load_map("chapter1")
    session = main_module.build_local_session("chapter1", 1, chapter_map=chapter_map)
    view = session.snapshot()
    created = {}

    class FakeClient:
        def __init__(self, host, port, *, on_broadcast=None, on_disconnect=None):
            self.on_broadcast = on_broadcast
            self.sent = []
            self.closed = False
            created["client"] = self

        def connect(self, claim_token=None, name=None):
            self.on_broadcast(view)

        def send_intent(self, intent):
            self.sent.append(intent)

        def close(self):
            self.closed = True

    joined = main_module.run_online_ui(
        ("127.0.0.1", 1),
        chapter_map,
        pump=scripted_pump([[pygame.event.Event(pygame.QUIT)]]),
        frames=5,
        client_factory=FakeClient,
    )

    assert joined is True
    assert created["client"].closed is True


def test_run_online_ui_reports_connection_failure(capsys):
    class FailingClient:
        def __init__(self, host, port, *, on_broadcast=None, on_disconnect=None):
            pass

        def connect(self, claim_token=None, name=None):
            raise OSError("拒绝连接")

    joined = main_module.run_online_ui(
        ("127.0.0.1", 1), board.load_map("chapter1"), client_factory=FailingClient
    )

    assert joined is False
    assert "连接 Host 失败" in capsys.readouterr().out


# ---- 大厅界面接线（issue #47）----


class LobbyClient:
    """记录 ready / start 顶层消息的假客户端（大厅阶段不涉及对局意图）。"""

    def __init__(self, *args, **kwargs):
        self.prepare_flags = []
        self.starts = 0

    def connect(self, claim_token=None, name=None):
        pass

    def send_ready(self, ready=True):
        self.prepare_flags.append(bool(ready))

    def send_start(self):
        self.starts += 1

    def send_intent(self, intent):
        pass

    def close(self):
        pass


def make_lobby_view(capacity=2, can_start=False):
    # 座位默认「已创建角色」：这些用例测的是等待房间本身，不测角色创建页。
    return {
        "type": "lobby",
        "capacity": capacity,
        "started": False,
        "can_start": can_start,
        "seats": [
            {
                "seat": seat,
                "occupied": seat <= capacity,
                "ready": seat == 1,
                "created": seat <= capacity,
                "has_save": False,
            }
            for seat in range(1, capacity + 1)
        ],
    }


def lobby_controller(seat, lobby):
    controller = main_module.RemoteController(board.load_map("chapter1"))
    controller.seat = seat
    controller.lobby_view = lobby
    controller.client = LobbyClient()
    return controller


def test_run_ui_lobby_click_prepare_sends_ready_message():
    controller = lobby_controller(2, make_lobby_view())
    layout = main_module.ui_render.make_lobby_layout(2)
    x, y, w, h = layout.prepare_rect
    pump = scripted_pump(
        [
            [
                pygame.event.Event(
                    pygame.MOUSEBUTTONDOWN, button=1, pos=(x + w // 2, y + h // 2)
                )
            ],
            [pygame.event.Event(pygame.QUIT)],
        ]
    )

    main_module.run_ui(controller, pump=pump, frames=5)

    assert controller.client.prepare_flags == [True]
    assert controller.client.starts == 0


def test_run_ui_lobby_host_click_start_sends_start_message():
    controller = lobby_controller(1, make_lobby_view(can_start=True))
    layout = main_module.ui_render.make_lobby_layout(2)
    x, y, w, h = layout.start_rect
    pump = scripted_pump(
        [
            [
                pygame.event.Event(
                    pygame.MOUSEBUTTONDOWN, button=1, pos=(x + w // 2, y + h // 2)
                )
            ],
            [pygame.event.Event(pygame.QUIT)],
        ]
    )

    main_module.run_ui(controller, pump=pump, frames=5)

    assert controller.client.starts == 1
    assert controller.client.prepare_flags == []


# ---- 主菜单（issue #41）----


def click_event(rect):
    x, y, w, h = rect
    return pygame.event.Event(
        pygame.MOUSEBUTTONDOWN, button=1, pos=(x + w // 2, y + h // 2)
    )


def key_event(key, text=""):
    """KEYDOWN 事件；``text`` 对应 pygame 的 ``event.unicode``（输入字符）。"""
    return pygame.event.Event(pygame.KEYDOWN, key=key, unicode=text)


def type_events(text):
    """把一段地址 / 端口文本拆成 KEYDOWN 事件（按键位无关，只看 unicode）。"""
    return [key_event(pygame.K_UNKNOWN, char) for char in text]


def test_run_menu_single_flow_returns_action():
    pump = scripted_pump(
        [
            [click_event(menu_module.button_rects()[menu_module.SCREEN_SINGLE])],
            [
                click_event(menu_module.option_rect(0)),
                click_event(menu_module.confirm_rect()),
            ],
        ]
    )

    action = main_module.run_menu(pump=pump, frames=10)

    assert action == menu_module.MenuAction(menu_module.ACTION_SINGLE, players=1)


def test_escape_with_pending_check_cancels_instead_of_quitting():
    """检定待确认时 Esc 不退出进程，而是转成「放弃检定」。"""
    chapter_map = board.load_map("chapter1")
    player = PlayerCharacter("玩家1", "战士", 1, x=5, y=8)
    session = GameSession(
        chapter_id="chapter1",
        cells=chapter_map.cells,
        players=[player],
        event_engine=EventEngine("chapter1"),
    )
    session.step({"type": "action", "action": "investigate"})
    controller = main_module.LocalController(session, chapter_map)
    layout = main_module.ui_render.make_layout(chapter_map)
    assert controller.view["pending_check"] is not None

    keep_going = main_module._handle_event(
        pygame,
        controller,
        chapter_map,
        layout,
        pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE),
    )

    assert keep_going is True              # 不再直接关窗退出
    assert session.pending_check is None   # Esc 被当作放弃检定


def test_run_menu_escape_on_main_screen_quits():
    pump = scripted_pump([[key_event(pygame.K_ESCAPE)]])

    assert main_module.run_menu(pump=pump, frames=10) is None


def test_run_menu_shows_initial_error_from_failed_launch(monkeypatch):
    seen = {}
    real_render = menu_module.render

    def recording_render(canvas, menu):
        seen.setdefault("error", menu.error)
        return real_render(canvas, menu)

    monkeypatch.setattr(menu_module, "render", recording_render)
    # 第一帧无事件，让菜单先渲染一次；第二帧 Esc 退出。
    pump = scripted_pump([[], [key_event(pygame.K_ESCAPE)]])

    message = "连接 Host 失败：目标计算机积极拒绝"
    assert main_module.run_menu(pump=pump, frames=10, error=message) is None

    assert seen["error"] == message


def test_run_menu_reopens_after_quit_with_error(monkeypatch):
    """第一次 run_menu 退出（pygame.quit）后，第二次仍能建窗并显示错误。"""
    assert (
        main_module.run_menu(
            pump=scripted_pump([[key_event(pygame.K_ESCAPE)]]), frames=10
        )
        is None
    )

    seen = {}
    real_render = menu_module.render

    def recording_render(canvas, menu):
        seen.setdefault("error", menu.error)
        return real_render(canvas, menu)

    monkeypatch.setattr(menu_module, "render", recording_render)
    pump = scripted_pump([[], [key_event(pygame.K_ESCAPE)]])

    message = "连接 Host 失败：目标计算机积极拒绝"
    assert main_module.run_menu(pump=pump, frames=10, error=message) is None

    assert seen["error"] == message


def test_run_menu_escape_on_sub_screen_goes_back_to_menu():
    pump = scripted_pump(
        [
            [click_event(menu_module.button_rects()[menu_module.SCREEN_CREATE])],
            [key_event(pygame.K_ESCAPE)],
            [click_event(menu_module.button_rects()[menu_module.SCREEN_SINGLE])],
            [click_event(menu_module.confirm_rect())],
        ]
    )

    action = main_module.run_menu(pump=pump, frames=10)

    assert action == menu_module.MenuAction(menu_module.ACTION_SINGLE, players=2)


def test_run_menu_join_flow_uses_keyboard_input():
    pump = scripted_pump(
        [
            [
                click_event(menu_module.button_rects()[menu_module.SCREEN_JOIN]),
                key_event(pygame.K_1, "1"),
                key_event(pygame.K_RETURN, "\r"),
            ]
        ]
    )

    action = main_module.run_menu(pump=pump, frames=10)

    assert action == menu_module.MenuAction(
        menu_module.ACTION_JOIN, host="1", port=menu_module.DEFAULT_PORT
    )


def test_run_menu_join_flow_accepts_colon_in_address():
    # Shift+; 的 unicode 是 ":"，物理键名仍是 K_SEMICOLON：必须按 unicode 取字符。
    pump = scripted_pump(
        [
            [
                click_event(menu_module.button_rects()[menu_module.SCREEN_JOIN]),
                *type_events("192.168.1.5:8765"),
                key_event(pygame.K_RETURN, "\r"),
            ]
        ]
    )

    action = main_module.run_menu(pump=pump, frames=10)

    assert action == menu_module.MenuAction(
        menu_module.ACTION_JOIN, host="192.168.1.5", port=8765
    )


def test_run_menu_ignores_non_ascii_but_accepts_keypad_digits():
    """非 ASCII 忽略；小键盘数字即使 unicode 是 ``[1]`` 也要能输进地址。"""
    pump = scripted_pump(
        [
            [
                click_event(menu_module.button_rects()[menu_module.SCREEN_JOIN]),
                key_event(pygame.K_UNKNOWN, "中"),  # 非 ASCII：忽略
                key_event(pygame.K_KP1, "[1]"),    # 小键盘：按物理键位兜底成 '1'
                key_event(pygame.K_1, "1"),
                key_event(pygame.K_RETURN, "\r"),
            ]
        ]
    )

    action = main_module.run_menu(pump=pump, frames=10)

    assert action == menu_module.MenuAction(
        menu_module.ACTION_JOIN, host="11", port=menu_module.DEFAULT_PORT
    )


def test_run_menu_returns_none_when_frames_run_out():
    pump = scripted_pump([])

    assert main_module.run_menu(pump=pump, frames=3) is None


def test_run_menu_collects_player_name_via_text_input():
    """名称经 TEXTINPUT 输入（中文），并随创建房间的 MenuAction 带出。"""
    pump = scripted_pump(
        [
            [
                click_event(menu_module.name_rect()),
                pygame.event.Event(pygame.TEXTINPUT, text="张三"),
                key_event(pygame.K_RETURN, "\r"),
                click_event(menu_module.button_rects()[menu_module.SCREEN_CREATE]),
            ],
            [click_event(menu_module.confirm_rect())],
        ]
    )

    action = main_module.run_menu(pump=pump, frames=10)

    assert action == menu_module.MenuAction(
        menu_module.ACTION_HOST,
        players=2,
        port=menu_module.DEFAULT_PORT,
        name="张三",
    )


def test_escape_in_name_editor_stops_editing_instead_of_quitting():
    pump = scripted_pump(
        [
            [click_event(menu_module.name_rect()), key_event(pygame.K_ESCAPE)],
            [
                click_event(
                    menu_module.button_rects()[menu_module.SCREEN_SINGLE]
                ),
                click_event(menu_module.confirm_rect()),
            ],
        ]
    )

    action = main_module.run_menu(pump=pump, frames=10)

    assert action == menu_module.MenuAction(menu_module.ACTION_SINGLE, players=2)


# ---- 结束页 to_menu 返回主菜单（issue #44）----


def test_run_ui_returns_to_menu_when_over_action_is_set():
    """run_ui 检测到 controller._over_action == "to_menu" 时返回 "to_menu"。"""
    chapter_map = board.load_map("chapter1")
    session = main_module.build_local_session("chapter1", 1, chapter_map=chapter_map)
    session.phase = session_module.PHASE_OVER
    session.outcome = session_module.OUTCOME_WIN
    controller = main_module.LocalController(session, chapter_map)
    controller.view = session.snapshot()

    # Enter 键在 PHASE_OVER 阶段触发 "to_menu"
    pump = scripted_pump(
        [[pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RETURN, unicode="\r")]]
    )

    result = main_module.run_ui(controller, pump=pump, frames=5)

    assert result == "to_menu"


def test_remote_controller_shows_check_popup_and_confirms():
    """联机两段式检定：Host 广播 pending_check 后客户端必须弹窗并可确认。

    此前只有 LocalController 维护 popup，联机客户端不弹窗，而 Host 状态机
    在 pending_check 期间拒绝一切其它意图 → 对局卡死。
    """
    chapter_map = board.load_map("chapter1")
    session = GameSession(
        chapter_id="chapter1",
        cells=chapter_map.cells,
        players=[PlayerCharacter("玩家1", "战士", 1, x=5, y=8)],
        event_engine=EventEngine("chapter1"),
    )
    session.step({"type": "action", "action": "investigate"})
    view = dict(session.snapshot(), your_seat=1)
    assert view["pending_check"] is not None

    class FakeClient:
        def __init__(self, host, port, *, on_broadcast=None, on_disconnect=None):
            self.sent = []

        def connect(self, claim_token=None, name=None):
            pass

        def send_intent(self, intent):
            self.sent.append(intent)

        def close(self):
            pass

    controller = main_module.RemoteController(chapter_map)
    controller.connect(("127.0.0.1", 1), client_factory=FakeClient)
    client = controller.client
    controller.on_broadcast(view)

    assert controller.popup is not None
    assert controller.popup["state"] == "prompt"
    assert controller.popup["event_id"] == view["pending_check"]["event_id"]

    controller.dispatch({"type": "ui", "action": "event_confirm"})
    assert client.sent[-1] == {"type": "action", "action": "confirm_check"}

    controller.dispatch({"type": "ui", "action": "event_cancel"})
    assert client.sent[-1] == {"type": "end_turn"}


def test_remote_controller_switches_from_prompt_to_result_popup():
    """Host 结算后广播带 pending_result，客户端弹窗要从描述态切到结果态。"""
    chapter_map = board.load_map("chapter1")
    session = GameSession(
        chapter_id="chapter1",
        cells=chapter_map.cells,
        players=[PlayerCharacter("玩家1", "战士", 1, x=5, y=8)],
        event_engine=EventEngine("chapter1"),
    )
    session.step({"type": "action", "action": "investigate"})
    pending_view = session.snapshot()

    controller = main_module.RemoteController(chapter_map)
    controller.on_broadcast(pending_view)
    assert controller.popup is not None

    session.step({"type": "action", "action": "confirm_check"})
    controller.on_broadcast(session.snapshot())

    assert controller.popup is not None
    assert controller.popup["state"] == "result"
    assert controller.popup["event_id"] == "E_004"


def test_menu_key_text_accepts_fullwidth_and_shifted_semicolon():
    """中文输入法下冒号要能进地址：全角「；」放行 + Shift+; 直接当冒号。"""
    class Event:
        def __init__(self, key, unicode):
            self.key = key
            self.unicode = unicode

    assert main_module._menu_key_text(pygame, Event(pygame.K_SEMICOLON, "；")) == "；"
    assert main_module._menu_key_text(pygame, Event(pygame.K_SEMICOLON, ";")) == ";"
    # unicode 为空时按物理键位兜底：分号/冒号键都给冒号，字母给 ASCII
    assert main_module._menu_key_fallback(pygame, pygame.K_SEMICOLON) == ":"
    assert main_module._menu_key_fallback(pygame, pygame.K_COLON) == ":"
    assert main_module._menu_key_fallback(pygame, pygame.K_a) == "a"

def test_remote_controller_ack_notifies_host_so_popup_stops_reopening():
    """结果弹窗「确定」要通知 Host 清 pending_result，否则广播会把它重新推回来。"""
    chapter_map = board.load_map("chapter1")
    session = GameSession(
        chapter_id="chapter1",
        cells=chapter_map.cells,
        players=[PlayerCharacter("玩家1", "战士", 1, x=5, y=8)],
        event_engine=EventEngine("chapter1"),
    )
    session.step({"type": "action", "action": "investigate"})
    session.step({"type": "action", "action": "confirm_check"})
    view = dict(session.snapshot(), your_seat=1)
    assert view["pending_result"] is not None

    class FakeClient:
        def __init__(self, host, port, *, on_broadcast=None, on_disconnect=None):
            self.sent = []

        def connect(self, claim_token=None, name=None):
            pass

        def send_intent(self, intent):
            self.sent.append(intent)

        def close(self):
            pass

    controller = main_module.RemoteController(chapter_map)
    controller.connect(("127.0.0.1", 1), client_factory=FakeClient)
    client = controller.client
    controller.on_broadcast(view)

    controller.dispatch({"type": "ui", "action": "event_ack"})

    assert controller.popup is None
    assert {"type": "action", "action": "ack_result"} in client.sent

    # Host 处理 ack 后广播不再带 pending_result，弹窗不会再被推回来。
    session.step({"type": "action", "action": "ack_result"})
    controller.on_broadcast(dict(session.snapshot(), your_seat=1))
    assert controller.popup is None
