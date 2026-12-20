"""权威服务器测试：本地回环连接、意图结算与广播、房满拒绝（issue #7）。

服务器不实现战斗细节，战斗结算用桩适配器注入；测试全部走 127.0.0.1 回环。
"""

import socket
import time

import pytest

from game import session as session_module
from game.character import PlayerCharacter
from game.event import EventResult
from game.net import protocol
from game.net.server import Server
from game.session import GameSession


def make_cells(width=3, height=3):
    return {
        (x, y): session_module.Cell()
        for x in range(width)
        for y in range(height)
    }


def make_player(seat, x=0, y=0):
    return PlayerCharacter(f"玩家{seat}", "战士", seat, x=x, y=y)


class StubResolver:
    """战斗结算桩：证明服务器只编排、不实现命中/伤害细节。"""

    def __init__(self):
        self.calls = []

    def resolve(self, action, actor, target):
        self.calls.append((action, actor, target))
        return {"log": []}


class StubCombatEventEngine:
    """事件桩：调查即触发一场遭遇战，签名与 EventEngine.run 一致。"""

    def run(self, event_id, *, trigger=None, party=None, consumed=None, flags=None):
        return EventResult(
            event_id=event_id,
            title=event_id,
            kind="combat",
            spawn_request={"enemies": ["杂兵"]},
        )


def make_session(players=None):
    return GameSession(
        chapter_id="chapter1",
        cells=make_cells(),
        players=players or [make_player(1), make_player(2, x=1, y=1)],
        resolver=StubResolver(),
    )


@pytest.fixture
def server():
    srv = Server(make_session(), port=0).start()
    yield srv
    srv.stop()


class LoopbackClient:
    """测试用最小客户端：按协议一行收发一条指令。"""

    def __init__(self, port, timeout=2.0):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=timeout)
        self.buffer = b""
        # 入房握手：服务器按 hello 分配 seat 后回欢迎快照。
        self.sock.sendall(protocol.encode_message({"type": "hello"}))

    def send(self, message):
        self.sock.sendall(protocol.encode_message(message))

    def send_intent(self, intent):
        self.send({"type": "intent", "intent": intent})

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
        """跳过不关心的帧（如加入时的大厅广播），返回第一条命中的消息。"""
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


def test_start_binds_port_and_accepts_clients(server):
    assert server.host == "127.0.0.1"
    assert server.port > 0

    client = LoopbackClient(server.port)

    assert wait_for(lambda: server.client_count == 1)
    client.close()


def test_new_client_receives_current_snapshot_on_join(server):
    client = LoopbackClient(server.port)
    assert wait_for(lambda: server.client_count == 1)

    welcome = client.recv()

    assert welcome["type"] == "broadcast"
    assert welcome["phase"] == session_module.PHASE_EXPLORE
    assert welcome["current_seat"] == 1
    client.close()


def test_intent_is_resolved_by_state_machine_and_broadcast_to_all(server):
    first = LoopbackClient(server.port)
    second = LoopbackClient(server.port)
    assert wait_for(lambda: server.client_count == 2)
    first.recv_until(lambda message: message.get("type") == "broadcast")
    second.recv_until(lambda message: message.get("type") == "broadcast")

    first.send_intent({"type": "end_turn"})

    broadcast_first = first.recv_until(
        lambda message: message.get("type") == "broadcast"
    )
    broadcast_second = second.recv_until(
        lambda message: message.get("type") == "broadcast"
    )

    assert broadcast_first == broadcast_second
    assert broadcast_first["type"] == "broadcast"
    assert broadcast_first["phase"] == session_module.PHASE_EXPLORE
    assert broadcast_first["current_seat"] == 2
    # 广播只含结算快照，不含随机源内部状态
    assert "rng" not in broadcast_first
    assert "seed" not in broadcast_first

    first.close()
    second.close()


def test_invalid_intent_replies_error_to_sender_only(server):
    first = LoopbackClient(server.port)
    second = LoopbackClient(server.port)
    assert wait_for(lambda: server.client_count == 2)
    first.recv_until(lambda message: message.get("type") == "broadcast")
    second.recv_until(lambda message: message.get("type") == "broadcast")

    first.send_intent({"type": "move", "path": [[9, 9]]})

    reply = first.recv_until(lambda message: message.get("type") == "error")
    assert reply["type"] == "error"

    second.sock.settimeout(0.3)
    assert (
        second.recv_until(lambda message: message.get("type") == "error", timeout=0.5)
        is None
    )

    assert server.session.current_seat == 1
    assert (server.session.players[0].x, server.session.players[0].y) == (0, 0)

    first.close()
    second.close()


def test_unknown_message_type_replies_error(server):
    client = LoopbackClient(server.port)
    assert wait_for(lambda: server.client_count == 1)
    client.recv()

    client.send({"type": "hello"})

    reply = client.recv()
    assert reply["type"] == "error"
    assert "未知消息类型" in reply["message"]

    client.close()


def test_broken_frame_replies_protocol_error_and_closes(server):
    client = LoopbackClient(server.port)
    assert wait_for(lambda: server.client_count == 1)
    client.recv()

    client.sock.sendall(b'{"type":}\n')

    reply = client.recv()
    assert reply["type"] == "error"
    assert "协议错误" in reply["message"]
    assert client.recv() is None

    client.close()


def test_fifth_client_is_rejected_when_room_is_full():
    players = [make_player(seat) for seat in range(1, 5)]
    srv = Server(make_session(players), port=0).start()
    clients = []
    try:
        clients = [LoopbackClient(srv.port) for _ in range(4)]
        assert wait_for(lambda: srv.client_count == 4)

        extra = LoopbackClient(srv.port)

        reply = extra.recv()
        assert reply["type"] == "error"
        assert "房间已满" in reply["message"]
        assert extra.recv() is None
        extra.close()
    finally:
        for client in clients:
            client.close()
        srv.stop()


def test_stop_closes_client_connections(server):
    client = LoopbackClient(server.port)
    assert wait_for(lambda: server.client_count == 1)
    client.recv()

    server.stop()

    assert client.recv() is None
    client.close()


def test_combat_attack_intent_goes_through_injected_adapter():
    cells = make_cells()
    cells[(0, 0)] = session_module.Cell(event_id="ambush-01")
    session = GameSession(
        chapter_id="chapter1",
        cells=cells,
        players=[make_player(1), make_player(2, x=1, y=1)],
        event_engine=StubCombatEventEngine(),
        resolver=StubResolver(),
    )
    srv = Server(session, port=0).start()
    try:
        client = LoopbackClient(srv.port)
        assert wait_for(lambda: srv.client_count == 1)
        client.recv()

        client.send_intent({"type": "action", "action": "investigate"})
        entering = client.recv()
        assert entering["phase"] == session_module.PHASE_COMBAT

        client.send_intent({"type": "action", "action": "attack", "target": 0})
        attacked = client.recv()

        assert attacked["type"] == "broadcast"
        assert attacked["phase"] == session_module.PHASE_COMBAT
        assert session.resolver.calls == [("attack", session.players[0], session.enemies[0])]
        client.close()
    finally:
        srv.stop()
