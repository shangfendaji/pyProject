"""端到端联机准备流程测试（issue #42）。

用真实 `Client` + `Server` 走 127.0.0.1 回环，串起一局的准备流程：
开房者认领 seat 1、加入者按连接顺序获配 seat 2/3、未准备时开局被拒、
准备 / 取消准备切换、全员准备后开局成功、准备阶段掉线释放 seat、
Host 掉线其余玩家收到本局结束。

图形界面的「准备 / 开始」按钮与大厅绘制依赖刘雨杰的 `render_lobby` /
`handle_lobby_click`（issue #47），属 #42 的外部阻塞项；这里验证的是
入口共用同一套 Server / Client 协议链路，不依赖 pygame 与第二台机器。
"""

import time

from game import config
from game import session as session_module
from game.character import PlayerCharacter
from game.net.client import Client
from game.net.server import Server
from game.session import GameSession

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
