"""玩家名称透传测试（主菜单 → 入房握手，v1.4）。

名称在主菜单统一输入，经 `MenuAction.name` 逐层传到 `Client.connect(name=...)`，
随 `hello` / `claim_host` 发出。这里验证透传链，握手字段本身由
`tests/test_client.py` 覆盖。
"""

from game import board as board_module
from game import main as main_module
from game import menu as menu_module


def test_launch_action_passes_name_to_host_game(monkeypatch):
    called = {}

    def fake_host_game(port, **kwargs):
        called["port"] = port
        called.update(kwargs)
        return True

    monkeypatch.setattr(main_module, "host_game", fake_host_game)
    action = menu_module.MenuAction(
        menu_module.ACTION_HOST, players=2, port=9000, name="张三"
    )

    assert main_module.launch_action(action) == 0
    assert called["port"] == 9000
    assert called["name"] == "张三"


def test_launch_action_passes_name_to_join(monkeypatch):
    called = {}

    def fake_run_online_ui(address, chapter_map, **kwargs):
        called["address"] = address
        called.update(kwargs)
        return True

    monkeypatch.setattr(main_module, "run_online_ui", fake_run_online_ui)
    action = menu_module.MenuAction(
        menu_module.ACTION_JOIN, host="10.0.0.2", port=9000, name="李四"
    )

    assert main_module.launch_action(action) == 0
    assert called["address"] == ("10.0.0.2", 9000)
    assert called["name"] == "李四"


def test_host_game_passes_name_when_connecting(monkeypatch):
    captured = {}

    class FakeServer:
        def __init__(self, session, **kwargs):
            self.port = 8765
            self.host_token = "token"

        def start(self):
            return self

        def stop(self):
            pass

    def fake_run_online_ui(address, chapter_map, **kwargs):
        captured.update(kwargs)
        return True

    monkeypatch.setattr(main_module, "Server", FakeServer)
    monkeypatch.setattr(main_module, "run_online_ui", fake_run_online_ui)

    assert main_module.host_game(0, console=False, name="张三") is True
    assert captured["name"] == "张三"
    assert captured["claim_token"] == "token"


def test_remote_controller_connect_forwards_name():
    captured = {}

    class FakeClient:
        def __init__(self, host, port, *, on_broadcast=None, on_disconnect=None):
            pass

        def connect(self, claim_token=None, name=None):
            captured["claim_token"] = claim_token
            captured["name"] = name

    controller = main_module.RemoteController(board_module.load_map("chapter1"))
    controller.connect(("127.0.0.1", 8765), client_factory=FakeClient, name="张三")

    assert captured["name"] == "张三"
    assert captured["claim_token"] is None
