"""读档 / 新开房间测试（issue #72）。

创建房间页二选一进 `MenuAction.load_save`；读档房在开局前按玩家名称用
`SaveManager.find_by_name` 恢复角色构筑，新开房保持新建角色。
"""

import socket
import time

from game import config
from game import main as main_module
from game import menu as menu_module
from game import session as session_module
from game.character import PlayerCharacter
from game.net import protocol
from game.net.server import MODE_LOAD, MODE_NEW, Server
from game.save import SaveManager
from game.session import GameSession


def make_session(names=("爱丽丝", "鲍勃")):
    cells = {
        (x, y): session_module.Cell() for x in range(3) for y in range(3)
    }
    roles = ("战士", "游侠", "法师", "医师")
    players = [
        PlayerCharacter(name, roles[index % len(roles)], index + 1, x=index % 3, y=0)
        for index, name in enumerate(names)
    ]
    return GameSession(chapter_id="chapter1", cells=cells, players=players)


class LoopbackClient:
    """测试用最小客户端：连上后带名称 hello，按协议一行收发一条指令。"""

    def __init__(self, port, name=None, timeout=2.0):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=timeout)
        self.buffer = b""
        message = {"type": "hello"}
        if name is not None:
            message["name"] = name
        self.sock.sendall(protocol.encode_message(message))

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


def is_type(kind):
    return lambda message: message.get("type") == kind


def write_save(manager, name, role="法师", slot=1):
    """写入一份存档：角色带与新建角色不同的职业、坐标、血量与撤离状态。"""
    saved = PlayerCharacter(name, role, 1, x=9, y=9, hp=1)
    saved.evacuated = True
    manager.save(
        slot=slot,
        chapter="chapter1",
        characters=[saved],
        consumed_events={"E_001"},
        defeated_enemies=[],
    )


def join_room(server, name):
    client = LoopbackClient(server.port, name=name)
    return client, client.recv_until(is_type("broadcast"))


def create_character(client, role, seat):
    """准备阶段提交角色创建（报了名称的座位要先创建才能开局，spec 3.6）。

    ``seat`` 用来只等本座位的 ``character_created``：别的座位创建也会广播同类型消息。
    """
    client.send(
        {
            "type": "create_character",
            "role": role,
            "attributes": dict(config.ROLES[role]["default_attributes"]),
            "weapon": None,
            "skills": [],
            "spells": [],
        }
    )
    return client.recv_until(
        lambda message: message.get("type") == "character_created"
        and message.get("seat") == seat
    )


def start_two_player_room(host, other):
    other.send({"type": "ready", "ready": True})
    host.recv_until(
        lambda message: message.get("type") == "lobby"
        and message.get("can_start") is True
    )
    host.send({"type": "start"})
    assert host.recv_until(is_type("started")) is not None


def test_load_save_room_restores_character_by_name(tmp_path):
    manager = SaveManager(save_dir=tmp_path)
    write_save(manager, "爱丽丝", role="法师")
    server = Server(
        make_session(), port=0, load_save=True, save_manager=manager
    ).start()
    try:
        host, host_welcome = join_room(server, "爱丽丝")
        other, other_welcome = join_room(server, "鲍勃")

        assert host_welcome["lobby"]["mode"] == MODE_LOAD
        assert host_welcome["lobby"]["seats"][0]["name"] == "爱丽丝"
        # 欢迎快照是各自连上那一刻的大厅状态：鲍勃加入前 seat 2 还没有名称。
        assert host_welcome["lobby"]["seats"][1]["name"] is None
        assert other_welcome["lobby"]["seats"][1]["name"] == "鲍勃"
        assert host_welcome["has_save"] is True
        assert other_welcome["has_save"] is False

        # 读档房：命中存档的 seat 不用创建；没命名的鲍勃要自己创建。
        assert create_character(other, "游侠", seat=2) is not None

        start_two_player_room(host, other)
        other.recv_until(is_type("started"))

        restored = server.session.players[0]
        assert restored.name == "爱丽丝"
        assert restored.role == "法师"
        assert restored.seat == 1
        # 新对局按本图出生点满状态入场，旧存档的坐标/血量/撤离状态不沿用。
        assert (restored.x, restored.y) == (0, 0)
        assert restored.hp == restored.max_hp
        assert restored.stamina == restored.max_stamina
        assert restored.mana == restored.max_mana
        assert restored.evacuated is False
        # 名称未命中存档的 seat 保留新角色。
        assert server.session.players[1].role == "游侠"
    finally:
        host.close()
        other.close()
        server.stop()


def test_new_game_room_broadcasts_new_mode_and_keeps_created_characters(tmp_path):
    manager = SaveManager(save_dir=tmp_path)
    write_save(manager, "爱丽丝", role="法师")
    server = Server(
        make_session(), port=0, load_save=False, save_manager=manager
    ).start()
    try:
        host, host_welcome = join_room(server, "爱丽丝")
        other, other_welcome = join_room(server, "鲍勃")

        assert host_welcome["lobby"]["mode"] == MODE_NEW
        assert host_welcome["has_save"] is False
        assert other_welcome["has_save"] is False

        # 新开房：所有报了名称的座位都要创建角色（都不按存档恢复）。
        assert create_character(host, "战士", seat=1) is not None
        assert create_character(other, "游侠", seat=2) is not None

        start_two_player_room(host, other)
        other.recv_until(is_type("started"))

        assert server.session.players[0].role == "战士"
        assert server.session.players[0].name == "爱丽丝"
    finally:
        host.close()
        other.close()
        server.stop()


def test_launch_action_passes_load_save_to_host_game(monkeypatch):
    called = {}

    def fake_host_game(port, **kwargs):
        called["port"] = port
        called.update(kwargs)
        return True

    monkeypatch.setattr(main_module, "host_game", fake_host_game)

    action = menu_module.MenuAction(
        menu_module.ACTION_HOST, players=2, port=9000, load_save=True
    )

    assert main_module.launch_action(action) == 0
    assert called["port"] == 9000
    assert called["load_save"] is True


def test_host_game_wires_load_save_into_server(monkeypatch, tmp_path):
    captured = {}

    class FakeServer:
        def __init__(self, session, **kwargs):
            captured.update(kwargs)
            self.port = 8765
            self.host_token = "token"

        def start(self):
            return self

        def stop(self):
            pass

    monkeypatch.setattr(main_module, "Server", FakeServer)
    monkeypatch.setattr(main_module, "run_online_ui", lambda *args, **kwargs: True)

    manager = SaveManager(save_dir=tmp_path)
    assert (
        main_module.host_game(0, load_save=True, save_manager=manager, console=False)
        is True
    )

    assert captured["load_save"] is True
    assert captured["save_manager"] is manager


def test_menu_load_save_choice_reaches_action():
    menu = menu_module.MainMenu()
    menu.open(menu_module.SCREEN_CREATE)
    menu.set_save_mode(True)

    assert menu.confirm().load_save is True
