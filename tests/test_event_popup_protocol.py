"""事件弹窗三态广播测试（issue #71）。

弹窗状态由 Host 持有：event_prompt → 触发者 event_confirm → Host 掷骰 →
event_result → 全体 event_ack → event_close。结算用 mock 回调注入，验证本票
只负责协议与广播流转，不依赖谢诗祺的两段式结算实现。
"""

import socket
import time

import pytest

from game import session as session_module
from game.character import PlayerCharacter
from game.net import protocol
from game.net.client import Client
from game.net.event_popup import EventPopup, PopupError
from game.net.server import Server
from game.session import GameSession

PROMPT_BRANCHES = [
    {"key": "critical_success", "label": "大成功", "text": "效果翻倍"},
    {"key": "success", "label": "成功", "text": "你读懂了符文"},
    {"key": "failure", "label": "失败", "text": "什么也没发生"},
    {"key": "critical_failure", "label": "大失败", "text": "惩罚翻倍"},
]

RESULT = {
    "roll": {"die": "d20", "value": 15, "modifier": 2, "total": 17, "dc": 12},
    "success": True,
    "outcome": "success",
    "outcome_label": "成功",
    "text": "你读懂了符文",
}


def make_session(player_count=2):
    cells = {
        (x, y): session_module.Cell() for x in range(3) for y in range(3)
    }
    players = [
        PlayerCharacter(
            f"玩家{seat}",
            "战士" if seat == 1 else "游侠",
            seat,
            x=(seat - 1) % 3,
            y=(seat - 1) // 3,
        )
        for seat in range(1, player_count + 1)
    ]
    return GameSession(chapter_id="chapter1", cells=cells, players=players)


class LoopbackClient:
    """测试用最小客户端：连上后自动 hello，按协议一行收发一条指令。"""

    def __init__(self, port, timeout=2.0):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=timeout)
        self.buffer = b""
        self.sock.sendall(protocol.encode_message({"type": "hello"}))

    def send(self, message):
        self.sock.sendall(protocol.encode_message(message))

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


def is_type(kind):
    return lambda message: message.get("type") == kind


@pytest.fixture
def room():
    server = Server(make_session(), port=0).start()
    first = LoopbackClient(server.port)
    second = LoopbackClient(server.port)
    assert wait_for(lambda: server.client_count == 2)
    assert first.recv_until(is_type("broadcast")) is not None
    assert second.recv_until(is_type("broadcast")) is not None
    yield server, first, second
    first.close()
    second.close()
    server.stop()


def open_prompt(server, settle=None, trigger_seat=2, event_id="E_003"):
    return server.open_event_prompt(
        event_id,
        title="古老石碑",
        description="石碑上刻着难辨的符文",
        branches=PROMPT_BRANCHES,
        trigger_seat=trigger_seat,
        settle=settle or (lambda: dict(RESULT)),
    )


def test_prompt_confirm_result_and_close_flow(room):
    server, first, second = room
    calls = []

    def settle():
        calls.append("settle")
        return dict(RESULT)

    open_prompt(server, settle=settle)

    prompt = first.recv_until(is_type("event_prompt"))
    assert prompt is not None
    assert prompt["event_id"] == "E_003"
    assert prompt["title"] == "古老石碑"
    assert prompt["description"] == "石碑上刻着难辨的符文"
    assert prompt["branches"] == PROMPT_BRANCHES
    assert prompt["trigger_seat"] == 2
    assert second.recv_until(is_type("event_prompt"))["event_id"] == "E_003"

    second.send({"type": "event_confirm", "event_id": "E_003"})

    assert first.recv_until(is_type("event_confirm"))["trigger_seat"] == 2
    result = first.recv_until(is_type("event_result"))
    assert calls == ["settle"]
    assert result["event_id"] == "E_003"
    assert result["trigger_seat"] == 2
    assert result["roll"] == RESULT["roll"]
    assert result["success"] is True
    assert result["outcome_label"] == "成功"
    assert result["text"] == "你读懂了符文"
    assert second.recv_until(is_type("event_result"))["roll"]["total"] == 17

    first.send({"type": "event_ack", "event_id": "E_003"})
    first.sock.settimeout(0.3)
    assert first.recv_until(is_type("event_close")) is None
    assert server.event_popup.active is True

    second.send({"type": "event_ack", "event_id": "E_003"})

    closed = second.recv_until(is_type("event_close"))
    assert closed is not None
    assert closed["event_id"] == "E_003"
    assert closed["acked"] == [1, 2]
    assert first.recv_until(is_type("event_close"))["acked"] == [1, 2]
    assert server.event_popup.active is False


def test_only_trigger_can_confirm(room):
    server, first, second = room
    calls = []
    open_prompt(server, settle=lambda: calls.append(1) or dict(RESULT))
    assert second.recv_until(is_type("event_prompt")) is not None

    first.send({"type": "event_confirm", "event_id": "E_003"})

    rejected = first.recv_until(is_type("error"))
    assert rejected is not None
    assert rejected["message"] == "只有触发者可以掷骰"
    assert calls == []
    assert server.event_popup.state == "prompt"


def test_event_messages_need_matching_popup(room):
    server, first, second = room

    second.send({"type": "event_confirm"})
    assert second.recv_until(is_type("error"))["message"] == "当前没有事件弹窗"
    second.send({"type": "event_ack"})
    assert second.recv_until(is_type("error"))["message"] == "当前没有事件弹窗"

    open_prompt(server)
    assert second.recv_until(is_type("event_prompt")) is not None

    second.send({"type": "event_ack"})
    assert second.recv_until(is_type("error"))["message"] == "事件结果尚未产生"

    second.send({"type": "event_confirm", "event_id": "E_999"})
    assert second.recv_until(is_type("error"))["message"] == "事件不匹配"
    assert server.event_popup.state == "prompt"


def test_open_twice_is_rejected(room):
    server, first, second = room
    open_prompt(server)
    assert first.recv_until(is_type("event_prompt")) is not None

    with pytest.raises(PopupError):
        open_prompt(server)


def test_failed_settlement_keeps_prompt_state(room):
    server, first, second = room

    def broken():
        raise session_module.SessionError("骰子坏了")

    open_prompt(server, settle=broken)
    assert second.recv_until(is_type("event_prompt")) is not None

    second.send({"type": "event_confirm"})

    rejected = second.recv_until(is_type("error"))
    assert rejected is not None
    assert "事件结算失败" in rejected["message"]
    assert server.event_popup.state == "prompt"


def test_trigger_disconnect_closes_prompt(room):
    server, first, second = room
    open_prompt(server)
    assert first.recv_until(is_type("event_prompt")) is not None

    second.close()

    closed = first.recv_until(is_type("event_close"))
    assert closed is not None
    assert closed["event_id"] == "E_003"
    assert closed["acked"] == []
    assert wait_for(lambda: server.event_popup.active is False)


def test_disconnect_after_result_no_longer_waited_for(room):
    server, first, second = room
    open_prompt(server)
    assert second.recv_until(is_type("event_prompt")) is not None
    second.send({"type": "event_confirm"})
    assert first.recv_until(is_type("event_result")) is not None
    assert second.recv_until(is_type("event_result")) is not None

    first.send({"type": "event_ack"})
    second.close()

    closed = first.recv_until(is_type("event_close"))
    assert closed is not None
    assert closed["acked"] == [1]
    assert wait_for(lambda: server.event_popup.active is False)


def test_client_sends_popup_messages():
    sent = []
    client = Client()
    client.send_message = sent.append

    client.send_event_confirm("E_003")
    client.send_event_ack()

    assert sent == [
        {"type": "event_confirm", "event_id": "E_003"},
        {"type": "event_ack"},
    ]


def test_popup_requires_event_id():
    popup = EventPopup()

    with pytest.raises(PopupError):
        popup.open("")
