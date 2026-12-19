"""联机入口测试（issue #10）：--host / --join 与双方广播一致。

全部走 127.0.0.1 回环：一个 Host 服务器 + 两个控制台客户端（run_online），
不需要图形环境，也不需要第二台机器。
"""

import queue
import socket
import threading
import time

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
