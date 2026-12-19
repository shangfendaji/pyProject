"""端到端联机准备流程测试（issue #42）。

用真实 `Client` + `Server` 走 127.0.0.1 回环，串起一局的准备流程：
开房者认领 seat 1、加入者按连接顺序获配 seat 2/3、未准备时开局被拒、
准备 / 取消准备切换、全员准备后开局成功、准备阶段掉线释放 seat、
Host 掉线其余玩家收到本局结束。

最后一条用例改走图形入口：`RemoteController` + `handle_lobby_click`
（issue #47 的大厅按钮）驱动同一套真实 Server / Client，验证按钮
到开局的链路没有只在大厅测试里成立的假象；仍不依赖 pygame 与第二台机器。
"""

import time

from game import board
from game import config
from game import main as main_module
from game import session as session_module
from game.character import PlayerCharacter
from game.net.client import Client
from game.net.server import Server
from game.session import GameSession
from game.ui import input as ui_input
from game.ui import render as ui_render

# seat 序 → 职业：与 main.ROLE_ORDER（即 config.ROLES 的定义顺序）一致。
ROLE_ORDER = tuple(config.ROLES)


def make_session():
    """三人局：seat 序 = config.ROLES 顺序，与生产入口保持一致。"""
    cells = {(x, y): session_module.Cell() for x in range(3) for y in range(3)}
    players = [
        PlayerCharacter(f"玩家{seat}", ROLE_ORDER[seat - 1], seat)
        for seat in range(1, 4)
    ]
    for player in players:
        player.x, player.y = player.seat - 1, 0
    return GameSession(chapter_id="chapter1", cells=cells, players=players)


class Recorder:
    """收集某个客户端收到的广播，便于按条件等待。"""

    def __init__(self):
        self.messages = []

    def on_broadcast(self, message):
        self.messages.append(message)

    def mark(self):
        """当前已收到的消息数；配合 wait_after 只看这一步之后的新消息。"""
        return len(self.messages)


def wait_after(recorder, index, predicate, timeout=2.0):
    """等 mark 之后第一条满足 predicate 的消息；超时返回 None。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for message in list(recorder.messages[index:]):
            if predicate(message):
                return message
        time.sleep(0.01)
    return None


def wait_for(predicate, timeout=2.0):
    """等 predicate() 成立；广播由接收线程异步写回控制器，需要轮询。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def center(rect):
    x, y, w, h = rect
    return x + w // 2, y + h // 2


def connect(server, recorder, claim_token=None):
    client = Client(
        "127.0.0.1", server.port, on_broadcast=recorder.on_broadcast
    )
    return client.connect(claim_token=claim_token)


def seat_of(message, seat):
    for item in message.get("seats", []):
        if item.get("seat") == seat:
            return item
    return None


def is_lobby(predicate=None):
    def match(message):
        if message.get("type") != "lobby":
            return False
        return predicate(message) if predicate else True

    return match


def test_three_players_go_from_lobby_to_started():
    server = Server(
        make_session(), port=0, require_start=True, reserve_host=True
    ).start()
    host_rec, second_rec, third_rec = Recorder(), Recorder(), Recorder()
    host = second = third = None
    try:
        # 开房者认领预留的 seat 1，两个加入者按连接顺序拿 seat 2、3。
        host = connect(server, host_rec, claim_token=server.host_token)
        assert wait_after(host_rec, 0, lambda m: m.get("your_seat") == 1)
        second = connect(server, second_rec)
        assert wait_after(second_rec, 0, lambda m: m.get("your_seat") == 2)
        third = connect(server, third_rec)
        assert wait_after(third_rec, 0, lambda m: m.get("your_seat") == 3)
        assert server.lobby.occupied_seats == (1, 2, 3)

        # 有人未准备：Host 点开始被拒，且提示缺哪些 seat。
        index = host_rec.mark()
        host.send_start()
        rejected = wait_after(host_rec, index, lambda m: m.get("type") == "error")
        assert rejected is not None
        assert "还有玩家未准备" in rejected["message"]
        assert "seat 2" in rejected["message"]
        assert "seat 3" in rejected["message"]
        assert server.lobby.started is False

        # 准备 / 取消准备切换：两个人都准备好之前不能开局。
        index = host_rec.mark()
        second.send_ready()
        second_prepared = wait_after(
            host_rec, index, is_lobby(lambda m: seat_of(m, 2)["ready"] is True)
        )
        assert second_prepared is not None
        assert second_prepared["can_start"] is False

        index = host_rec.mark()
        third.send_ready()
        everyone_prepared = wait_after(
            host_rec, index, is_lobby(lambda m: m["can_start"])
        )
        assert everyone_prepared is not None
        assert everyone_prepared["unready_seats"] == []

        index = host_rec.mark()
        second.send_ready(False)
        assert wait_after(
            host_rec,
            index,
            is_lobby(
                lambda m: seat_of(m, 2)["ready"] is False and not m["can_start"]
            ),
        ) is not None

        index = host_rec.mark()
        second.send_ready()
        assert (
            wait_after(host_rec, index, is_lobby(lambda m: m["can_start"]))
            is not None
        )

        # 全员准备：Host 开局，三个人都收到「对局开始」。
        marks = [recorder.mark() for recorder in (host_rec, second_rec, third_rec)]
        host.send_start()
        for recorder, index in zip((host_rec, second_rec, third_rec), marks):
            started = wait_after(
                recorder, index, lambda m: m.get("type") == "started"
            )
            assert started is not None
            assert started["seats"] == [1, 2, 3]
        assert server.lobby.started is True
    finally:
        for client in (third, second, host):
            if client is not None:
                client.close()
        server.stop()


def test_seat_frees_when_player_leaves_lobby_and_host_ends_game():
    server = Server(
        make_session(), port=0, require_start=True, reserve_host=True
    ).start()
    host_rec, second_rec, third_rec = Recorder(), Recorder(), Recorder()
    host = second = third = None
    try:
        host = connect(server, host_rec, claim_token=server.host_token)
        assert wait_after(host_rec, 0, lambda m: m.get("your_seat") == 1)
        second = connect(server, second_rec)
        assert wait_after(second_rec, 0, lambda m: m.get("your_seat") == 2)
        third = connect(server, third_rec)
        assert wait_after(third_rec, 0, lambda m: m.get("your_seat") == 3)

        index = host_rec.mark()
        second.send_ready()
        assert (
            wait_after(
                host_rec, index, is_lobby(lambda m: seat_of(m, 2)["ready"] is True)
            )
            is not None
        )

        # 准备阶段 B 掉线：seat 2 回到未分配、准备清除，Host 重新看到「缺 seat 2」。
        index = host_rec.mark()
        second.close()
        freed = wait_after(host_rec, index, is_lobby(lambda m: 2 in m["missing_seats"]))
        assert freed is not None
        assert seat_of(freed, 2) == {"seat": 2, "occupied": False, "ready": False}
        assert freed["can_start"] is False
        assert seat_of(freed, 3)["occupied"] is True

        # Host 掉线：余下的客户端收到本局结束。
        index = third_rec.mark()
        host.close()
        ended = wait_after(third_rec, index, lambda m: m.get("type") == "game_over")
        assert ended is not None
        assert "本局结束" in ended["message"]
    finally:
        for client in (third, second, host):
            if client is not None:
                client.close()
        server.stop()


def test_ui_buttons_walk_real_room_from_lobby_to_started():
    """大厅按钮经图形入口直达真实 Host：准备、拒绝开局、全员准备后开局。"""
    server = Server(
        make_session(), port=0, require_start=True, reserve_host=True
    ).start()
    controls = [
        main_module.RemoteController(board.load_map("chapter1")) for _ in range(3)
    ]
    host, second, third = controls
    try:
        host.connect(("127.0.0.1", server.port), claim_token=server.host_token)
        assert wait_for(lambda: host.seat == 1 and host.lobby_view is not None)
        second.connect(("127.0.0.1", server.port))
        third.connect(("127.0.0.1", server.port))
        assert wait_for(
            lambda: host.lobby_view["capacity"] == 3
            and len(host.lobby_view["seats"]) == 3
            and all(seat["occupied"] for seat in host.lobby_view["seats"])
        )

        # 有人未准备：按钮禁用（不产生意图），强行发 start 会被 Host 拒绝并提示。
        lobby = host.lobby_view
        layout = ui_render.make_lobby_layout(ui_render.lobby_capacity(lobby))
        assert (
            ui_input.handle_lobby_click(
                center(layout.start_rect), lobby, layout=layout, your_seat=host.seat
            )
            is None
        )
        host.dispatch({"type": "start"})
        assert wait_for(lambda: "还有玩家未准备" in host.notice)
        assert host.lobby_view["started"] is False

        # 加入者点各自的「准备」按钮：意图经控制器发给真实 Host。
        for control in (second, third):
            assert wait_for(
                lambda control=control: control.seat is not None
                and control.lobby_view is not None
            )
            lobby = control.lobby_view
            layout = ui_render.make_lobby_layout(ui_render.lobby_capacity(lobby))
            intent = ui_input.handle_lobby_click(
                center(layout.prepare_rect),
                lobby,
                layout=layout,
                your_seat=control.seat,
            )
            assert intent == {"type": "ready", "ready": True}
            control.dispatch(intent)
        assert wait_for(lambda: host.lobby_view["can_start"] is True)

        # 全员准备后 Host 点「开始」：三个客户端都收到开局。
        lobby = host.lobby_view
        layout = ui_render.make_lobby_layout(ui_render.lobby_capacity(lobby))
        start = ui_input.handle_lobby_click(
            center(layout.start_rect), lobby, layout=layout, your_seat=host.seat
        )
        assert start == {"type": "start"}
        host.dispatch(start)
        assert wait_for(
            lambda: all(
                control.lobby_view is not None
                and control.lobby_view.get("started")
                for control in controls
            )
        )
        assert server.lobby.started is True
    finally:
        for control in controls:
            control.close()
        server.stop()
