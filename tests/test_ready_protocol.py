"""准备协议与开局控制测试（issue #40）。

走 127.0.0.1 回环：准备/取消准备、开局校验、全员准备开局广播、
准备阶段掉线释放 seat、Host 掉线本局结束。
"""

import socket
import time

from game import config
from game import session as session_module
from game.character import PlayerCharacter
from game.net import protocol
from game.net.server import Server
from game.session import GameSession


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
    def __init__(self, port, timeout=2.0):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=timeout)
        self.buffer = b""

    def send_message(self, message):
        self.sock.sendall(protocol.encode_message(message))

    def send_ready(self, ready=True):
        self.send_message({"type": "ready", "ready": ready})

    def send_start(self):
        self.send_message({"type": "start"})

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


def connect(server, claim_token=None, name=None):
    client = LoopbackClient(server.port)
    if claim_token is None:
        join = {"type": "hello"}
    else:
        join = {"type": "claim_host", "token": claim_token}
    if name is not None:
        join["name"] = name
    client.send_message(join)
    return client


def welcome(client):
    return client.recv_until(lambda message: message.get("type") == "broadcast")


def lobby_of(client, predicate=None):
    def match(message):
        if message.get("type") != "lobby":
            return False
        return predicate(message) if predicate else True

    return client.recv_until(match)


def create_character(client, role="战士", seat=None, skills=(), spells=()):
    """准备阶段提交角色创建并等 ``character_created``（v1.4 spec 3.6）。

    报了名称的座位必须先创建才能开局，名称相关的用例都要走这一步。
    ``seat`` 用来只等本座位的广播——别的座位创建也会广播同类型消息。
    """
    client.send_message(
        {
            "type": "create_character",
            "role": role,
            "attributes": dict(config.ROLES[role]["default_attributes"]),
            "weapon": None,
            "skills": list(skills),
            "spells": list(spells),
        }
    )
    return client.recv_until(
        lambda message: message.get("type") == "character_created"
        and (seat is None or message.get("seat") == seat)
    )


def test_ready_broadcasts_lobby_state_and_enables_start():
    server = Server(make_session(), port=0).start()
    try:
        first = connect(server)
        second = connect(server)
        welcome(first)
        join_view = welcome(second)["lobby"]

        assert join_view["can_start"] is False
        assert join_view["unready_seats"] == [2]

        second.send_ready()

        ready = lobby_of(
            first, lambda message: message["seats"][1]["ready"] is True
        )
        assert ready["can_start"] is True
        assert ready["unready_seats"] == []
        assert ready["seats"][0] == {
            "seat": 1, "occupied": True, "ready": True, "name": None,
            "created": False, "has_save": False, "role": "战士",
        }
    finally:
        server.stop()


def test_start_is_rejected_until_everyone_is_ready():
    server = Server(make_session(), port=0).start()
    try:
        first = connect(server)
        second = connect(server)
        welcome(first)
        welcome(second)

        first.send_start()
        rejected = first.recv_until(lambda message: message.get("type") == "error")

        assert rejected is not None
        assert "还有玩家未准备" in rejected["message"]
        assert "seat 2" in rejected["message"]

        second.sock.settimeout(0.3)
        assert (
            second.recv_until(lambda message: message.get("type") == "started")
            is None
        )
    finally:
        server.stop()


def test_only_host_can_start():
    server = Server(make_session(), port=0).start()
    try:
        first = connect(server)
        second = connect(server)
        welcome(first)
        welcome(second)
        second.send_ready()
        lobby_of(first, lambda message: message["can_start"] is True)

        second.send_start()
        rejected = second.recv_until(lambda message: message.get("type") == "error")

        assert rejected is not None
        assert rejected["message"] == "只有 Host 可以开局"
        assert server.lobby.started is False
    finally:
        server.stop()


def test_all_ready_start_broadcasts_started_to_everyone():
    server = Server(make_session(), port=0).start()
    try:
        first = connect(server)
        second = connect(server)
        welcome(first)
        welcome(second)
        second.send_ready()
        lobby_of(first, lambda message: message["can_start"] is True)

        first.send_start()

        started_first = first.recv_until(
            lambda message: message.get("type") == "started"
        )
        started_second = second.recv_until(
            lambda message: message.get("type") == "started"
        )

        assert started_first is not None
        assert started_second is not None
        assert started_first["message"] == "对局开始"
        assert started_first["seats"] == [1, 2]
        assert started_second["seats"] == [1, 2]
        assert server.lobby.started is True
    finally:
        server.stop()


def test_start_writes_join_names_into_characters():
    server = Server(make_session(), port=0).start()
    try:
        first = connect(server, name="甲")
        second = connect(server, name="乙")
        welcome(first)
        welcome(second)
        second.send_ready()
        lobby_of(first, lambda message: message["can_start"] is True)
        # 报了名称的座位要先创建角色才能开局（v1.4 spec 3.6）。
        assert create_character(first, seat=1) is not None
        assert create_character(second, seat=2) is not None

        first.send_start()

        assert (
            first.recv_until(lambda message: message.get("type") == "started")
            is not None
        )
        assert [player.name for player in server.session.players] == ["甲", "乙"]

        # 名称写回角色后，后续快照广播直接带新名字，不需要额外字段。
        first.send_message({"type": "intent", "intent": {"type": "end_turn"}})
        view = first.recv_until(
            lambda message: message.get("type") == "broadcast"
            and message.get("players")
        )
        assert [player["name"] for player in view["players"]] == ["甲", "乙"]
    finally:
        server.stop()


def test_missing_or_blank_join_name_keeps_original_character_name():
    server = Server(make_session(), port=0).start()
    try:
        first = connect(server)
        second = connect(server, name="   ")
        welcome(first)
        welcome(second)
        second.send_ready()
        lobby_of(first, lambda message: message["can_start"] is True)

        first.send_start()

        assert (
            first.recv_until(lambda message: message.get("type") == "started")
            is not None
        )
        assert [player.name for player in server.session.players] == ["玩家1", "玩家2"]
        assert server.lobby.name_of(1) is None
    finally:
        server.stop()


def test_non_string_join_name_is_rejected():
    server = Server(make_session(), port=0).start()
    try:
        client = LoopbackClient(server.port)
        client.send_message({"type": "hello", "name": 123})

        reply = client.recv()
        assert reply["type"] == "error"
        assert "name 需为字符串" in reply["message"]
        # 拒绝后的断开由 _reject 统一处理，已由 test_room_full_rejection_is_delivered_reliably 覆盖。
        client.close()
    finally:
        server.stop()


def test_overlong_join_name_is_rejected():
    server = Server(make_session(), port=0).start()
    try:
        client = LoopbackClient(server.port)
        client.send_message({"type": "hello", "name": "名" * 33})

        reply = client.recv()
        assert reply["type"] == "error"
        assert "name 过长" in reply["message"]
        client.close()

        # 上限内的名称照常入房并记下。
        ok = connect(server, name="名" * 32)
        welcome(ok)
        assert server.lobby.name_of(1) == "名" * 32
        ok.close()
    finally:
        server.stop()


def test_host_claim_name_is_written_to_host_character():
    server = Server(make_session(), port=0, reserve_host=True).start()
    try:
        host = connect(server, claim_token=server.host_token, name="Host甲")
        guest = connect(server, name="乙")
        welcome(host)
        welcome(guest)
        guest.send_ready()
        lobby_of(host, lambda message: message["can_start"] is True)
        assert create_character(host, seat=1) is not None
        assert create_character(guest, seat=2) is not None

        host.send_start()

        assert (
            host.recv_until(lambda message: message.get("type") == "started")
            is not None
        )
        assert [player.name for player in server.session.players] == ["Host甲", "乙"]
    finally:
        server.stop()


def test_name_is_only_checked_on_join_messages():
    """非入房消息不校验 name，回的是「请先加入房间」。"""
    server = Server(make_session(), port=0).start()
    try:
        client = LoopbackClient(server.port)
        client.send_message({"type": "ready", "ready": True, "name": 123})

        reply = client.recv()
        assert reply["type"] == "error"
        assert "请先加入房间" in reply["message"]
        client.close()
    finally:
        server.stop()


def test_disconnect_clears_seat_and_ready_state():
    server = Server(make_session(), port=0).start()
    try:
        first = connect(server)
        second = connect(server)
        welcome(first)
        welcome(second)
        second.send_ready()
        lobby_of(first, lambda message: message["can_start"] is True)

        second.close()

        after = lobby_of(
            first, lambda message: 2 in message["missing_seats"]
        )
        assert after["seats"][1] == {
            "seat": 2, "occupied": False, "ready": False, "name": None,
            "created": False, "has_save": False,
        }
        assert after["can_start"] is False
        assert after["seats"][0]["ready"] is True
    finally:
        server.stop()


def test_room_full_rejection_is_delivered_reliably():
    """满员拒绝要先读掉入房消息再关连接，否则客户端可能收到 RST 而看不到提示。"""
    server = Server(make_session(2), port=0).start()
    try:
        first = connect(server)
        second = connect(server)
        welcome(first)
        welcome(second)

        for _ in range(5):
            extra = connect(server)
            reply = extra.recv_until(
                lambda message: message.get("type") == "error"
            )
            assert reply is not None
            assert "房间已满" in reply["message"]
            extra.close()
            assert server.client_count == 2
    finally:
        server.stop()


def test_host_disconnect_ends_the_game_for_others():
    server = Server(make_session(), port=0).start()
    try:
        first = connect(server)
        second = connect(server)
        welcome(first)
        welcome(second)

        first.close()

        ended = second.recv_until(lambda message: message.get("type") == "game_over")

        assert ended is not None
        assert "本局结束" in ended["message"]
        assert server.lobby.host_connected is False
    finally:
        server.stop()


def test_intents_are_rejected_before_game_starts():
    server = Server(make_session(), port=0, require_start=True).start()
    try:
        host = connect(server)
        teammate = connect(server)
        welcome(host)
        welcome(teammate)

        host.send_message({"type": "intent", "intent": {"type": "end_turn"}})

        rejected = host.recv_until(lambda message: message.get("type") == "error")
        assert rejected is not None
        assert rejected["message"] == "对局尚未开始"
        assert server.session.current_seat == 1
        assert server.session.log == []

        teammate.send_ready()
        lobby_of(host, lambda message: message["can_start"] is True)
        host.send_start()
        host.recv_until(lambda message: message.get("type") == "started")
        teammate.recv_until(lambda message: message.get("type") == "started")

        host.send_message({"type": "intent", "intent": {"type": "end_turn"}})
        settled = host.recv_until(
            lambda message: message.get("type") == "broadcast"
            and message.get("current_seat") == 2
        )
        assert settled is not None
    finally:
        server.stop()


def test_host_claims_reserved_seat_with_token():
    session = make_session(3)
    server = Server(session, port=0, require_start=True, reserve_host=True).start()
    try:
        remote = connect(server)
        assert welcome(remote)["your_seat"] == 2

        impostor = connect(server, claim_token="错误令牌")
        denied = impostor.recv_until(lambda message: message.get("type") == "error")
        assert denied["message"] == "无效的 Host 令牌"

        host = connect(server, claim_token=server.host_token)
        claimed = welcome(host)
        assert claimed["your_seat"] == 1
        assert server.lobby.occupied_seats == (1, 2)
    finally:
        server.stop()


def test_host_can_claim_even_when_remote_slots_are_full():
    server = Server(make_session(2), port=0, reserve_host=True).start()
    try:
        # 远程先占满非 Host 名额（seat 2）。
        remote = connect(server)
        assert welcome(remote)["your_seat"] == 2

        host = connect(server, claim_token=server.host_token)

        assert welcome(host)["your_seat"] == 1
        assert server.lobby.occupied_seats == (1, 2)
    finally:
        server.stop()


def test_single_player_room_skips_ready_phase():
    server = Server(
        make_session(1), port=0, require_start=True, reserve_host=True
    ).start()
    try:
        host = connect(server, claim_token=server.host_token)
        assert welcome(host)["your_seat"] == 1
        assert server.require_start is False

        host.send_message({"type": "intent", "intent": {"type": "end_turn"}})
        settled = host.recv_until(
            lambda message: message.get("type") == "broadcast"
            and "log" in message
            and bool(message["log"])
        )
        assert settled is not None
    finally:
        server.stop()


def test_room_capacity_matches_player_count():
    session = make_session(2)
    server = Server(session, port=0).start()
    try:
        first = connect(server)
        second = connect(server)
        welcome(first)
        welcome(second)

        extra = connect(server)
        rejected = extra.recv_until(lambda message: message.get("type") == "error")

        assert rejected is not None
        assert "房间已满" in rejected["message"]
        assert server.lobby.capacity == 2
    finally:
        server.stop()


def test_ready_is_rejected_after_game_started():
    server = Server(make_session(), port=0).start()
    try:
        first = connect(server)
        second = connect(server)
        welcome(first)
        welcome(second)
        second.send_ready()
        lobby_of(first, lambda message: message["can_start"] is True)
        first.send_start()
        second.recv_until(lambda message: message.get("type") == "started")

        second.send_ready(False)
        rejected = second.recv_until(lambda message: message.get("type") == "error")

        assert rejected is not None
        assert rejected["message"] == "对局已开始"
    finally:
        server.stop()
