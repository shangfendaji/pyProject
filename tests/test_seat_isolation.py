"""服务器 seat 分配与意图隔离测试（issue #39）。

走 127.0.0.1 回环：验证连接按顺序获配 seat、欢迎快照带 your_seat、
非当前回合的意图被拒且状态不变、当前回合的意图正常结算并广播。
"""

import socket
import time

from game import session as session_module
from game.character import PlayerCharacter
from game.net import protocol
from game.net.server import Server
from game.session import GameSession


def make_session():
    cells = {
        (x, y): session_module.Cell() for x in range(3) for y in range(3)
    }
    players = [
        PlayerCharacter(f"玩家{seat}", "战士" if seat == 1 else "游侠", seat)
        for seat in range(1, 5)
    ]
    for player in players:
        player.x, player.y = (player.seat - 1) % 3, (player.seat - 1) // 3
    return GameSession(chapter_id="chapter1", cells=cells, players=players)


class LoopbackClient:
    """测试用最小客户端：按协议一行收发一条指令。"""

    def __init__(self, port, timeout=2.0):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=timeout)
        self.buffer = b""
        # 入房握手：服务器按 hello 分配 seat 后回欢迎快照。
        self.sock.sendall(protocol.encode_message({"type": "hello"}))

    def send_intent(self, intent):
        self.sock.sendall(
            protocol.encode_message({"type": "intent", "intent": intent})
        )

    def recv(self):
        while b"\n" not in self.buffer:
            try:
                chunk = self.sock.recv(4096)
            except (ConnectionResetError, socket.timeout):
                return None
            if not chunk:
                return None
            self.buffer += chunk
        frame, self.buffer = self.buffer.split(b"\n", 1)
        return protocol.decode_stream(frame + b"\n")[0]

    def recv_until(self, predicate, timeout=2.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            message = self.recv()
            if message is None:
                return None
            if predicate(message):
                return message
        return None

    def close(self):
        self.sock.close()


def wait_for(predicate, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def connect(server):
    return LoopbackClient(server.port)


def test_welcome_reports_seat_assigned_in_connection_order():
    server = Server(make_session(), port=0).start()
    try:
        first = connect(server)
        second = connect(server)

        welcome_first = first.recv_until(lambda m: m.get("type") == "broadcast")
        welcome_second = second.recv_until(lambda m: m.get("type") == "broadcast")

        assert welcome_first["your_seat"] == 1
        assert welcome_second["your_seat"] == 2
        assert server.lobby.occupied_seats == (1, 2)
    finally:
        server.stop()


def test_non_current_seat_intent_is_rejected_without_state_change():
    server = Server(make_session(), port=0).start()
    try:
        first = connect(server)
        second = connect(server)
        first.recv_until(lambda m: m.get("type") == "broadcast")
        second.recv_until(lambda m: m.get("type") == "broadcast")

        second.send_intent({"type": "end_turn"})
        rejected = second.recv_until(lambda m: m.get("type") == "error")

        assert rejected is not None
        assert rejected["message"] == "不是你的回合"
        assert server.session.current_seat == 1
        assert server.session.log == []
    finally:
        server.stop()


def test_current_seat_intent_settles_and_broadcasts_to_all():
    server = Server(make_session(), port=0).start()
    try:
        first = connect(server)
        second = connect(server)
        first.recv_until(lambda m: m.get("type") == "broadcast")
        second.recv_until(lambda m: m.get("type") == "broadcast")

        first.send_intent({"type": "end_turn"})

        def ended_by_seat_one(message):
            return message.get("type") == "broadcast" and message.get(
                "current_seat"
            ) == 2

        seen_by_first = first.recv_until(ended_by_seat_one)
        seen_by_second = second.recv_until(ended_by_seat_one)

        assert seen_by_first is not None
        assert seen_by_second is not None
        assert seen_by_first["log"] == seen_by_second["log"]
        assert "玩家1 结束回合" in seen_by_first["log"]

        # 轮到 seat 2 后，它的意图不再被拒（4 人局，下一位是 seat 3）。
        second.send_intent({"type": "end_turn"})
        back_to_third = first.recv_until(
            lambda m: m.get("type") == "broadcast" and m.get("current_seat") == 3
        )
        assert back_to_third is not None
    finally:
        server.stop()


def test_disconnect_frees_seat_for_next_player():
    server = Server(make_session(), port=0).start()
    try:
        first = connect(server)
        second = connect(server)
        first.recv_until(lambda m: m.get("type") == "broadcast")
        second.recv_until(lambda m: m.get("type") == "broadcast")

        second.close()

        assert wait_for(lambda: server.lobby.occupied_seats == (1,))

        third = connect(server)
        welcome = third.recv_until(lambda m: m.get("type") == "broadcast")

        assert welcome["your_seat"] == 2
    finally:
        server.stop()


def test_fifth_connection_is_rejected():
    server = Server(make_session(), port=0).start()
    try:
        clients = [connect(server) for _ in range(4)]
        for index, client in enumerate(clients, start=1):
            welcome = client.recv_until(lambda m: m.get("type") == "broadcast")
            assert welcome["your_seat"] == index

        fifth = connect(server)
        rejected = fifth.recv_until(lambda m: m.get("type") == "error")

        assert rejected is not None
        assert "房间已满" in rejected["message"]
        assert fifth.recv() is None
    finally:
        server.stop()
