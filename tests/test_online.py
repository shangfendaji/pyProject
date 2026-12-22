"""联机入口测试（issue #10）：--host / --join 与双方广播一致。

全部走 127.0.0.1 回环：一个 Host 服务器 + 两个控制台客户端（run_online），
不需要图形环境，也不需要第二台机器。
"""

import io
import queue
import socket
import threading
import time
from contextlib import redirect_stdout

import pytest

from game import main as main_module
from game import session as session_module
from game.character import PlayerCharacter
from game.net.client import Client
from game.net.server import Server
from game.session import GameSession


def make_session():
    cells = {(x, y): session_module.Cell() for x in range(3) for y in range(3)}
    players = [
        PlayerCharacter("玩家1", "战士", 1),
        PlayerCharacter("玩家2", "游侠", 2, x=1, y=1),
    ]
    return GameSession(chapter_id="chapter1", cells=cells, players=players)


def start_console_client(address):
    """在后台线程跑一个联机控制台客户端，返回 (线程, 输入队列, 输出, 结果)。"""
    inbox = queue.Queue()
    output = []
    result = {}

    def read():
        return inbox.get()

    def target():
        result["joined"] = main_module.run_online(
            address, read=read, write=output.append
        )

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    return thread, inbox, output, result


def wait_until(predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def rendered_lines(output):
    """过滤出渲染器产出的行，去掉「已加入房间」等会话提示。"""
    return [line for line in output if line.startswith(("—— ", "  "))]


def test_parse_address_defaults_and_explicit_port():
    assert main_module.parse_address("192.168.1.5") == (
        "192.168.1.5",
        main_module.DEFAULT_PORT,
    )
    assert main_module.parse_address("192.168.1.5:9000") == ("192.168.1.5", 9000)
    with pytest.raises(ValueError):
        main_module.parse_address("192.168.1.5:abc")


def test_host_rejects_explore_attack_and_keeps_turn():
    server = Server(make_session(), port=0).start()
    received = []
    client = Client(server.host, server.port, on_broadcast=received.append).connect()
    try:
        assert wait_until(lambda: len(received) == 1)  # 欢迎快照

        client.send_intent({"type": "action", "action": "attack", "target": 2})

        assert wait_until(lambda: len(received) == 2)
        assert received[1]["type"] == "error"
        assert "探索阶段不能攻击" in received[1]["message"]
        assert server.session.current_seat == 1
    finally:
        client.close()
        server.stop()


def test_two_clients_receive_the_same_broadcast():
    server = Server(make_session(), port=0).start()
    address = ("127.0.0.1", server.port)
    try:
        first = start_console_client(address)
        second = start_console_client(address)
        assert wait_until(lambda: server.client_count == 2)

        # 两个客户端都先收到 Host 补发的当前对局快照与自己的 seat。
        assert wait_until(
            lambda: rendered_lines(first[2]) and rendered_lines(second[2])
        )
        assert wait_until(
            lambda: any("你的座位：seat 1" in line for line in first[2] + second[2])
        )
        # 只有 seat 1 的连接能行动，发结束回合的必须是那一个。
        seat_one = (
            first
            if any("你的座位：seat 1" in line for line in first[2])
            else second
        )

        seat_one[1].put("end")

        def both_saw_the_broadcast():
            marker = "玩家1 结束回合"
            return any(marker in line for line in first[2]) and any(
                marker in line for line in second[2]
            )

        assert wait_until(both_saw_the_broadcast)
        assert rendered_lines(first[2]) == rendered_lines(second[2])

        first[1].put("quit")
        second[1].put("quit")
        for thread, _, _, result in (first, second):
            thread.join(timeout=3)
            assert result["joined"] is True
    finally:
        server.stop()


def test_run_online_reports_connection_failure():
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()

    output = []

    joined = main_module.run_online(
        ("127.0.0.1", port), read=lambda: None, write=output.append
    )

    assert joined is False
    assert any(line.startswith("连接 Host 失败") for line in output)


def test_host_game_opens_room_and_joins_locally():
    inbox = queue.Queue()
    output = []
    result = {}

    def target():
        result["joined"] = main_module.host_game(
            0, read=inbox.get, write=output.append
        )

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    try:
        assert wait_until(
            lambda: any(session_module.PHASE_EXPLORE in line for line in output)
        )
        inbox.put("quit")
        thread.join(timeout=3)
    finally:
        if thread.is_alive():
            inbox.put("quit")

    assert result["joined"] is True
    assert any("房间已开启" in line for line in output)
    assert any("已加入房间" in line for line in output)


def test_host_game_with_single_player_can_enter_game():
    """--players 1 的单人调试房没有准备阶段：连上即可操作（回归）。"""
    inbox = queue.Queue()
    output = []
    result = {}

    def target():
        result["joined"] = main_module.host_game(
            0, player_count=1, read=inbox.get, write=output.append
        )

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    try:
        assert wait_until(
            lambda: any("你的座位：seat 1" in line for line in output)
        )
        inbox.put("end")
        inbox.put("quit")
        thread.join(timeout=3)
    finally:
        if thread.is_alive():
            inbox.put("quit")

    assert result["joined"] is True
    assert not any("对局尚未开始" in line for line in output)


def test_main_rejects_multiple_modes(capsys):
    assert main_module.main(["--single", "--host"]) == 1

    assert "只能选择" in capsys.readouterr().out


def test_main_rejects_bad_join_address(capsys):
    assert main_module.main(["--join", "192.168.1.5:abc"]) == 1

    assert "无法解析加入地址" in capsys.readouterr().out


def test_server_broadcasts_next_chapter_to_clients():
    """next_chapter 随欢迎快照与 intent 广播原样下发给每个客户端（issue #63）。"""
    session = make_session()
    # 在客户端连接前写入，覆盖 _send_welcome 的欢迎快照路径。
    session.next_chapter = "chapter2"
    server = Server(session, host="127.0.0.1", port=0, require_start=False).start()
    first, second = [], []
    client_a = Client("127.0.0.1", server.port, on_broadcast=first.append)
    client_b = Client("127.0.0.1", server.port, on_broadcast=second.append)
    try:
        client_a.connect()
        client_b.connect()

        # 欢迎快照：连上即带 next_chapter，先于任何 intent。
        # 只看 type=broadcast 的消息：client_b 加入触发的 lobby 广播可能先到，
        # 而 lobby 消息本来就没有 next_chapter 键。
        def has_welcome(messages):
            return any(
                m.get("type") == "broadcast" and m.get("next_chapter") == "chapter2"
                for m in messages
            )

        assert wait_until(lambda: has_welcome(first) and has_welcome(second))

        # intent 结算广播：快照字段同样透传。
        # 只看 type=broadcast 的消息：client_b 加入引起的 lobby 广播可能晚到，
        # 且 lobby 消息本来就没有 next_chapter 键。
        first.clear()
        second.clear()
        client_a.send_intent({"type": "end_turn"})
        assert wait_until(
            lambda: any(m.get("type") == "broadcast" for m in second)
            and all(
                m.get("next_chapter") == "chapter2"
                for m in first + second
                if m.get("type") == "broadcast"
            )
        )
    finally:
        client_a.close()
        client_b.close()
        server.stop()


# ---- main() 成功路径（issue #53）----


class _StdoutLines(io.TextIOBase):
    """把 print 的输出按行实时记进列表，便于在线程阻塞等输入时轮询。

    收集发生在后台线程与本线程之间：CPython 下 ``list.extend`` 原子，因此不需
    额外加锁。空行也照收，保证行数与 print 的实际输出一致（``print(end="")``
    这类无换行输出不会被丢弃）。
    """

    def __init__(self, lines):
        self._lines = lines

    def write(self, text):
        self._lines.extend(text.splitlines())
        return len(text)


class MainConsoleRun:
    """用输入队列替换 ``_console_read``，在后台线程跑 ``main(argv)``。

    ``--console`` 的 main 会阻塞在控制台读入，因此把读入换成队列；输出经
    ``redirect_stdout`` 实时收进 ``lines``（Client / Server 自身不 print，
    捕获是隔离的）。``code`` 为 main 返回码，线程结束后才有值。
    """

    def __init__(self):
        self.inbox = queue.Queue()
        self.lines = []
        self.code = None
        self.error = None
        self.thread = None

    def start(self, monkeypatch, argv):
        monkeypatch.setattr(main_module, "_console_read", self.inbox.get)

        def target():
            try:
                with redirect_stdout(_StdoutLines(self.lines)):
                    self.code = main_module.main(argv)
            except Exception as exc:  # 记录后由 stop() 的断言暴露原因
                self.error = exc

        self.thread = threading.Thread(target=target, daemon=True)
        self.thread.start()
        return self

    def feed(self, *commands):
        for command in commands:
            self.inbox.put(command)

    def mark(self):
        return len(self.lines)

    def wait_from(self, index, text, timeout=2.0):
        return wait_until(
            lambda: any(text in line for line in self.lines[index:]), timeout
        )

    def stop(self):
        """投 quit 并等 main 退出；超时未退出直接失败，避免 code 为 None 的误读。"""
        self.feed("quit")
        self.thread.join(timeout=3)
        if self.thread.is_alive():
            self.feed("quit")
            self.thread.join(timeout=3)
        assert not self.thread.is_alive(), "main() 未在超时内退出"
        return self.code


def test_main_host_console_binds_all_interfaces_and_exits_cleanly(monkeypatch):
    """`--host` 成功路径：开房、以 Host 身份加入、quit 正常退出，并绑 0.0.0.0。"""
    recorded = {}
    real_server = main_module.Server

    class RecordingServer(real_server):
        def __init__(self, *args, **kwargs):
            recorded["host"] = kwargs.get("host")
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(main_module, "Server", RecordingServer)
    run = MainConsoleRun().start(
        monkeypatch, ["--host", "--port", "0", "--console"]
    )
    try:
        assert run.wait_from(0, "房间已开启，端口")
        assert run.wait_from(0, "已加入房间")
        assert run.wait_from(0, "你的座位：seat 1")
    finally:
        code = run.stop()

    assert run.error is None
    assert code == 0
    assert recorded["host"] == "0.0.0.0"


def test_main_join_console_runs_prepare_commands_against_real_host(monkeypatch):
    """`--join` 成功路径：连上真 Host 后 ready / unready / start 都能执行。"""
    server = Server(
        make_session(), port=0, require_start=True, reserve_host=True
    ).start()
    run = MainConsoleRun().start(
        monkeypatch, ["--join", f"127.0.0.1:{server.port}", "--console"]
    )
    try:
        assert run.wait_from(0, "已加入房间")
        assert run.wait_from(0, "联机指令：ready")

        index = run.mark()
        run.feed("ready")
        assert run.wait_from(index, "seat 2：已准备")

        index = run.mark()
        run.feed("unready")
        assert run.wait_from(index, "seat 2：未准备")

        index = run.mark()
        run.feed("start")
        assert run.wait_from(index, "只有 Host 可以开局")
    finally:
        code = run.stop()
        server.stop()

    assert run.error is None
    assert code == 0


def test_main_host_console_start_reaches_started(monkeypatch):
    """Host 在控制台发 start 成功开局：另一客户端准备后 Host 收到「对局开始」。

    加入者用真实 ``Client`` 而不是第二个 ``main()``：``redirect_stdout`` 是进程级
    的，两个 main 线程同时捕获会互相覆盖，所以只有 Host 走完整入口。
    """
    recorded = {}
    real_server = main_module.Server

    class RecordingServer(real_server):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            recorded["server"] = self

    monkeypatch.setattr(main_module, "Server", RecordingServer)
    run = MainConsoleRun().start(
        monkeypatch, ["--host", "--port", "0", "--console"]
    )
    guest = None
    try:
        assert run.wait_from(0, "房间已开启，端口")
        guest = Client("127.0.0.1", recorded["server"].port)
        guest.connect()
        guest.send_ready()
        # Host 侧看到两人都已准备（can_start）后才发 start。
        assert run.wait_from(0, "seat 2：已准备"), "\n".join(run.lines)

        index = run.mark()
        run.feed("start")
        assert run.wait_from(index, "对局开始")
    finally:
        code = run.stop()
        if guest is not None:
            guest.close()

    assert run.error is None
    assert code == 0
