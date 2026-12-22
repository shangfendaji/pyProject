"""角色创建协议测试（v1.4 spec 3.6）。

覆盖 10 条拒绝情形、成功时替换该 seat 角色并广播 ``character_created``、
开局前的「未创建不能开局」门槛，以及掉线清除创建状态。
走 127.0.0.1 回环，服务器与状态机都是真实模块。
"""

import socket
import time

from game import config
from game import session as session_module
from game.character import PlayerCharacter
from game.net import protocol
from game.net.server import Server
from game.save import SaveManager
from game.session import GameSession


def make_session(count=2):
    cells = {(x, y): session_module.Cell() for x in range(3) for y in range(3)}
    roles = ("战士", "游侠", "法师", "医师")
    players = [
        PlayerCharacter(f"玩家{seat}", roles[(seat - 1) % len(roles)], seat,
                        x=seat - 1, y=0)
        for seat in range(1, count + 1)
    ]
    return GameSession(chapter_id="chapter1", cells=cells, players=players)


class LoopbackClient:
    """最小客户端：入房握手 + 一行一条 JSON 指令。"""

    def __init__(self, port, name=None, timeout=2.0, handshake=True):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=timeout)
        self.buffer = b""
        if not handshake:
            return
        message = {"type": "hello"}
        if name is not None:
            message["name"] = name
        self.send(message)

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

    def error_text(self, timeout=2.0):
        message = self.recv_until(
            lambda item: item.get("type") == "error", timeout=timeout
        )
        return None if message is None else message["message"]

    def close(self):
        self.sock.close()


def join(server, name=None):
    """带名称入房，返回 (客户端, 欢迎快照)。"""
    client = LoopbackClient(server.port, name=name)
    welcome = client.recv_until(lambda message: message.get("type") == "broadcast")
    return client, welcome


def payload(role="战士", **overrides):
    """一份合法的 create_character 消息（可覆盖任意字段构造拒绝用例）。"""
    template = config.ROLES.get(role, config.ROLES["战士"])
    message = {
        "type": "create_character",
        "role": role,
        "attributes": dict(template["default_attributes"]),
        "weapon": None,
        "skills": [],
        "spells": [],
    }
    message.update(overrides)
    return message


def create(client, role="战士", seat=None, **overrides):
    """提交创建并等本座位的 character_created（别的座位创建也会广播同类型消息）。"""
    client.send(payload(role, **overrides))
    return client.recv_until(
        lambda message: message.get("type") == "character_created"
        and (seat is None or message.get("seat") == seat)
    )


def wait_for(predicate, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


# ---- 成功路径 ----


def test_create_character_replaces_seat_and_broadcasts():
    server = Server(make_session(), port=0).start()
    try:
        host, host_welcome = join(server, "张三")
        guest, guest_welcome = join(server, "李四")
        assert host_welcome["your_seat"] == 1
        assert guest_welcome["your_seat"] == 2

        guest.send(
            payload("游侠", weapon="长弓", skills=["bandage"], spells=["hunters_mark"])
        )
        created = guest.recv_until(
            lambda message: message.get("type") == "character_created"
        )
        assert created == {
            "type": "character_created",
            "seat": 2,
            "role": "游侠",
            "name": "李四",
        }
        # 同一房间的其他玩家也收到「已创建」广播。
        assert (
            host.recv_until(lambda message: message.get("type") == "character_created")
            is not None
        )

        player = server.session.players[1]
        assert (player.name, player.role, player.seat) == ("李四", "游侠", 2)
        assert player.attributes == config.ROLES["游侠"]["default_attributes"]
        assert player.weapon_name == "长弓"
        # 保留建局时的出生点，按满资源入场。
        assert (player.x, player.y) == (1, 0)
        assert player.hp == player.max_hp
        assert player.stamina == player.max_stamina
        assert player.mana == player.max_mana
        # 竖向竖卡据此显示「已创建」，立绘按实际职业选（seat 1 仍是默认战士）。
        lobby = server._lobby_view()
        assert lobby["seats"][1]["created"] is True
        assert lobby["seats"][1]["role"] == "游侠"
        assert lobby["seats"][0]["role"] == "战士"
    finally:
        try:
            host.close()
            guest.close()
        finally:
            server.stop()


# ---- 拒绝情形（spec 3.6 的 10 条）----


def test_create_character_before_join_is_rejected():
    server = Server(make_session(), port=0).start()
    client = None
    try:
        client = LoopbackClient(server.port, handshake=False)
        # 第一条消息不是入房握手：服务器按「请先加入房间」拒绝。
        client.send(payload())
        assert client.error_text() == "请先加入房间（hello / claim_host）"
    finally:
        if client is not None:
            client.close()
        server.stop()


def test_nameless_seat_creates_with_default_name():
    """没报名称也走角色创建：名称按「玩家N」兜底（服务端统一补名）。"""
    server = Server(make_session(), port=0).start()
    client = None
    try:
        client, welcome = join(server)
        assert welcome["your_seat"] == 1
        # 大厅里仍记录「报了没」，兜底名只在服务端内部与 UI 展示时用。
        assert welcome["lobby"]["seats"][0]["name"] is None

        created = create(client, seat=1)
        assert created["name"] == "玩家1"
        player = server.session.players[0]
        assert (player.name, player.role) == ("玩家1", "战士")
        assert server._lobby_view()["seats"][0]["created"] is True
    finally:
        if client is not None:
            client.close()
        server.stop()


def test_create_character_is_rejected_after_start_and_when_repeated():
    server = Server(make_session(), port=0).start()
    try:
        host, _ = join(server, "张三")
        guest, _ = join(server, "李四")

        assert create(guest, seat=2) is not None
        guest.send(payload())
        assert guest.error_text() == "本座位已创建角色"

        guest.send({"type": "ready", "ready": True})
        assert create(host, seat=1) is not None
        host.send({"type": "start"})
        assert host.recv_until(
            lambda message: message.get("type") == "started"
        ) is not None

        host.send(payload())
        assert host.error_text() == "对局已开始"
    finally:
        host.close()
        guest.close()
        server.stop()


def test_create_character_rejects_bad_build_fields():
    server = Server(make_session(), port=0).start()
    try:
        client, _ = join(server, "张三")

        client.send(payload("盗贼"))
        assert client.error_text() == "未知职业：盗贼"

        # 34 点（Σ(属性-5)）不合法：透传 validate_attributes 的错误文本。
        client.send(payload(attributes={
            "力量": 16, "敏捷": 16, "体质": 16,
            "智力": 16, "感知": 9, "魅力": 5,
        }))
        assert "属性点分配总额须为 33" in client.error_text()

        client.send(payload(attributes=["力量"]))
        assert "属性不合法" in client.error_text()

        client.send(payload(weapon="魔剑"))
        assert client.error_text() == "未知武器：魔剑"

        client.send(payload(skills=["fire_bolt"]))
        assert client.error_text() == "该职业没有技能：fire_bolt"

        client.send(payload(spells=["fire_bolt"]))
        assert client.error_text() == "该职业没有法术：fire_bolt"

        client.send(payload(skills="power_strike"))
        assert client.error_text() == "技能须为数组"

        # 全部被拒后状态不变，仍可正常创建。
        assert create(client, seat=1) is not None
    finally:
        client.close()
        server.stop()


def test_load_room_rejects_create_when_name_has_save(tmp_path):
    manager = SaveManager(save_dir=tmp_path)
    saved = PlayerCharacter("爱丽丝", "法师", 1)
    manager.save(
        slot=1,
        chapter="chapter1",
        characters=[saved],
        consumed_events=[],
        defeated_enemies=[],
    )
    server = Server(
        make_session(), port=0, load_save=True, save_manager=manager
    ).start()
    try:
        client, welcome = join(server, "爱丽丝")
        assert welcome["has_save"] is True
        client.send(payload())
        assert client.error_text() == "该名称已有存档，无需创建"
    finally:
        client.close()
        server.stop()


# ---- 开局门槛 ----


def test_start_rejects_uncreated_named_seats():
    server = Server(make_session(), port=0).start()
    try:
        host, _ = join(server, "张三")
        guest, _ = join(server, "李四")
        guest.send({"type": "ready", "ready": True})
        host.recv_until(
            lambda message: message.get("type") == "lobby"
            and message.get("can_start") is True
        )

        host.send({"type": "start"})
        rejected = host.recv_until(
            lambda message: message.get("type") == "error"
        )
        assert rejected is not None
        assert rejected["message"] == "还有玩家未创建角色：seat 1"
        assert server.lobby.started is False

        assert create(host, seat=1) is not None
        assert create(guest, seat=2) is not None
        host.send({"type": "start"})
        assert host.recv_until(
            lambda message: message.get("type") == "started"
        ) is not None
    finally:
        host.close()
        guest.close()
        server.stop()


def test_nameless_seat_can_start_without_creating():
    """没报名称的座位不阻塞开局（控制台模式没有创建入口，沿用默认角色）。"""
    server = Server(make_session(), port=0).start()
    try:
        host, _ = join(server)
        guest, _ = join(server)
        guest.send({"type": "ready", "ready": True})
        host.recv_until(
            lambda message: message.get("type") == "lobby"
            and message.get("can_start") is True
        )
        host.send({"type": "start"})
        assert host.recv_until(
            lambda message: message.get("type") == "started"
        ) is not None
        assert server.session.players[0].name == "玩家1"
    finally:
        host.close()
        guest.close()
        server.stop()


def test_disconnect_clears_created_state():
    server = Server(make_session(), port=0).start()
    host = guest = replacement = None
    try:
        host, _ = join(server, "张三")
        guest, _ = join(server, "李四")
        assert create(guest, seat=2) is not None
        assert 2 in server._created

        guest.close()
        assert wait_for(lambda: server.lobby.occupied_seats == (1,))
        assert server._created == {}

        # 座位释放后新玩家接手 seat 2，可以重新创建。
        replacement, welcome = join(server, "王五")
        assert welcome["your_seat"] == 2
        assert welcome["lobby"]["seats"][1]["created"] is False
        assert create(replacement, "法师", seat=2) is not None
    finally:
        for client in (host, guest, replacement):
            if client is not None:
                client.close()
        server.stop()
