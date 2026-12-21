"""客户端测试：连接 Host、发送意图、接收广播、断线检测（issue #8）。

客户端不自行结算，测试用真实 Server + 状态机走 127.0.0.1 回环验证。
"""

import socket
import threading
import time

import pytest

from game import session as session_module
from game.character import PlayerCharacter
from game.net.client import Client, ClientError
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


def make_session():
    return GameSession(
        chapter_id="chapter1",
        cells=make_cells(),
        players=[make_player(1), make_player(2, x=1, y=1)],
    )


@pytest.fixture
def server():
    srv = Server(make_session(), port=0).start()
    yield srv
    srv.stop()


def wait_for(predicate, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def test_connect_and_receive_broadcast(server):
    received = []
    client = Client(server.host, server.port, on_broadcast=received.append).connect()
    assert wait_for(lambda: server.client_count == 1)
    # 连上后服务器先补发当前对局快照。
    assert wait_for(lambda: len(received) == 1)
    assert received[0]["type"] == "broadcast"
    assert received[0]["current_seat"] == 1

    client.send_intent({"type": "end_turn"})

    assert wait_for(lambda: len(received) == 2)
    message = received[1]
    assert message["type"] == "broadcast"
    assert message["phase"] == session_module.PHASE_EXPLORE
    assert message["current_seat"] == 2
    client.close()


def test_connect_with_name_sends_it_in_hello(server):
    client = Client(server.host, server.port).connect(name="张三")
    assert wait_for(lambda: server.client_count == 1)

    assert wait_for(lambda: server.lobby.name_of(1) == "张三")
    client.close()


def test_claim_host_sends_name_too():
    srv = Server(make_session(), port=0, reserve_host=True).start()
    try:
        client = Client(srv.host, srv.port).connect(
            claim_token=srv.host_token, name="Host甲"
        )
        assert wait_for(lambda: srv.lobby.name_of(1) == "Host甲")
        client.close()
    finally:
        srv.stop()


def test_connect_after_close_raises(server):
    client = Client(server.host, server.port).connect()
    assert wait_for(lambda: server.client_count == 1)

    client.close()
    assert wait_for(lambda: server.client_count == 0)

    with pytest.raises(ClientError):
        client.connect()


def test_send_intent_before_connect_raises():
    client = Client("127.0.0.1", 1)

    with pytest.raises(ClientError):
        client.send_intent({"type": "end_turn"})


def test_rejects_non_object_intent(server):
    client = Client(server.host, server.port).connect()
    assert wait_for(lambda: server.client_count == 1)

    with pytest.raises(ClientError):
        client.send_intent(["end_turn"])
    client.close()


def test_error_reply_is_delivered_to_client(server):
    received = []
    client = Client(server.host, server.port, on_broadcast=received.append).connect()
    assert wait_for(lambda: server.client_count == 1)
    assert wait_for(lambda: len(received) == 1)

    client.send_intent({"type": "move", "path": [[9, 9]]})

    assert wait_for(lambda: len(received) == 2)
    assert received[1]["type"] == "error"
    client.close()


def test_remote_close_triggers_disconnect_with_reason(server):
    reasons = []
    client = Client(server.host, server.port, on_disconnect=reasons.append).connect()
    assert wait_for(lambda: server.client_count == 1)

    server.stop()

    assert wait_for(lambda: reasons)
    assert "重开本局" in reasons[0]
    assert not client.connected


def test_own_close_does_not_trigger_disconnect(server):
    reasons = []
    client = Client(server.host, server.port, on_disconnect=reasons.append).connect()
    assert wait_for(lambda: server.client_count == 1)

    client.close()
    time.sleep(0.2)

    assert reasons == []
    assert not client.connected


def test_send_after_disconnect_raises(server):
    reasons = []
    client = Client(server.host, server.port, on_disconnect=reasons.append).connect()
    assert wait_for(lambda: server.client_count == 1)
    server.stop()
    assert wait_for(lambda: reasons)

    with pytest.raises(ClientError):
        client.send_intent({"type": "end_turn"})


class BrokenFrameServer:
    """只会发一帧坏数据的假服务器，用于验证客户端的解析容错。"""

    def __init__(self):
        self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen()
        self.port = self.listener.getsockname()[1]
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        try:
            conn, _ = self.listener.accept()
        except OSError:
            return
        try:
            conn.sendall(b'{"type":}\n')
            time.sleep(0.2)
        except OSError:
            pass
        finally:
            conn.close()

    def stop(self):
        self.listener.close()


def test_broken_frame_triggers_disconnect():
    reasons = []
    broken = BrokenFrameServer()
    try:
        client = Client(
            "127.0.0.1", broken.port, on_disconnect=reasons.append
        ).connect()

        assert wait_for(lambda: reasons)
        assert "无法解析" in reasons[0]
        assert not client.connected
    finally:
        broken.stop()
