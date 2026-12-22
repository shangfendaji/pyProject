"""大厅准备状态机测试（issue #37）。

纯模型：连接用任意可哈希对象模拟，不需要 socket / pygame / 图形环境。
"""

import ast
import inspect

import pytest

from game import lobby as lobby_module
from game.lobby import HOST_SEAT, Lobby, LobbyError


def make_lobby(capacity=4):
    return Lobby(capacity)


def test_host_is_seat_one_and_others_join_in_order():
    lobby = make_lobby()

    assert lobby.join("host") == HOST_SEAT
    assert lobby.join("b") == 2
    assert lobby.join("c") == 3
    assert lobby.join("d") == 4

    assert lobby.seat_of("b") == 2
    assert lobby.conn_of(3) == "c"
    assert lobby.occupied_seats == (1, 2, 3, 4)
    assert lobby.player_count == 4


def test_join_twice_returns_the_same_seat():
    lobby = make_lobby()

    assert lobby.join("host") == HOST_SEAT
    assert lobby.join("host") == HOST_SEAT
    assert lobby.player_count == 1


def test_room_capacity_limits_players():
    lobby = make_lobby(capacity=3)

    lobby.join("host")
    lobby.join("b")
    lobby.join("c")

    with pytest.raises(LobbyError, match="房间已满"):
        lobby.join("d")

    for bad in (1, 5):
        with pytest.raises(ValueError):
            Lobby(bad)


def test_host_is_always_ready_and_players_can_toggle():
    lobby = make_lobby()
    lobby.join("host")
    lobby.join("b")

    assert lobby.is_ready("host") is True
    assert lobby.set_ready("host", False) is True
    assert lobby.is_ready("host") is True

    assert lobby.set_ready("b") is True
    assert lobby.is_ready("b") is True
    assert lobby.unready_seats == ()

    assert lobby.set_ready("b", False) is False
    assert lobby.unready_seats == (2,)


def test_ready_requires_joined_connection():
    lobby = make_lobby()

    with pytest.raises(LobbyError, match="未加入大厅"):
        lobby.set_ready("ghost")

    assert lobby.is_ready("ghost") is False


def test_can_start_only_when_all_ready_and_at_least_two_players():
    lobby = make_lobby(capacity=3)
    lobby.join("host")

    assert lobby.can_start() is False  # 只有 Host，人数不足

    lobby.join("b")
    assert lobby.can_start() is False  # B 未准备

    lobby.set_ready("b")
    assert lobby.can_start() is True  # 2 人齐备可开

    lobby.join("c")
    assert lobby.can_start() is False  # C 未准备

    lobby.set_ready("c")
    assert lobby.can_start() is True  # 3 人齐备可开


def test_start_reports_reason_when_conditions_not_met():
    lobby = make_lobby()
    lobby.join("host")

    with pytest.raises(LobbyError, match="人数不足"):
        lobby.start()

    lobby.join("b")
    with pytest.raises(LobbyError, match="seat 2"):
        lobby.start()

    lobby.set_ready("b")
    assert lobby.start() == (1, 2)
    assert lobby.started is True
    assert lobby.can_start() is False

    with pytest.raises(LobbyError, match="对局已开始"):
        lobby.start()
    with pytest.raises(LobbyError, match="对局已开始"):
        lobby.join("c")


def test_leave_frees_seat_and_ready_state_without_affecting_others():
    lobby = make_lobby()
    lobby.join("host")
    lobby.join("b")
    lobby.join("c")
    lobby.set_ready("b")
    lobby.set_ready("c")

    assert lobby.leave("b") == 2

    assert lobby.seat_of("b") is None
    assert lobby.conn_of(2) is None
    assert lobby.occupied_seats == (1, 3)
    assert lobby.unready_seats == ()
    assert lobby.is_ready("c") is True
    assert lobby.missing_seats == (2, 4)
    assert lobby.can_start() is True

    # 空出的 seat 由下一个加入者补上。
    assert lobby.join("d") == 2
    assert lobby.leave("unknown") is None


def test_host_leaving_blocks_start():
    lobby = make_lobby()
    lobby.join("host")
    lobby.join("b")
    lobby.set_ready("b")

    assert lobby.leave("host") == HOST_SEAT

    assert lobby.host_connected is False
    assert lobby.can_start() is False
    with pytest.raises(LobbyError, match="Host 不在房间"):
        lobby.start()


def test_join_records_name_per_seat_and_leave_clears_it():
    lobby = make_lobby(capacity=3)

    lobby.join("host", "甲")
    lobby.join("b", "乙")
    lobby.join("c")

    assert lobby.name_of(1) == "甲"
    assert lobby.name_of(2) == "乙"
    assert lobby.name_of(3) is None

    assert lobby.leave("b") == 2
    assert lobby.name_of(2) is None

    # 空出来的 seat 换人后记的是新名字，不留旧名。
    assert lobby.join("d", "丁") == 2
    assert lobby.name_of(2) == "丁"


def test_claim_host_records_name_and_drops_old_seat_name():
    lobby = Lobby(capacity=3, reserve_host=True)
    lobby.join("Host", "甲")

    assert lobby.claim_host("Host", "Host甲") == 1
    assert lobby.name_of(1) == "Host甲"
    # 从 seat 2 挪到 seat 1 后，旧座位的名称随座位一起清掉。
    assert lobby.name_of(2) is None

    plain = Lobby(capacity=2, reserve_host=True)
    plain.join("远程", "乙")
    assert plain.claim_host("远程") == 1
    assert plain.name_of(1) is None  # 没报名称就不记


def test_view_snapshot_exposes_seats_and_readiness():
    lobby = make_lobby(capacity=3)
    lobby.join("host")
    lobby.join("b")
    lobby.set_ready("b")

    view = lobby.view()

    assert view["capacity"] == 3
    assert view["started"] is False
    assert view["can_start"] is True
    assert view["seats"] == [
        {"seat": 1, "occupied": True, "ready": True, "name": None},
        {"seat": 2, "occupied": True, "ready": True, "name": None},
        {"seat": 3, "occupied": False, "ready": False, "name": None},
    ]
    assert view["missing_seats"] == [3]
    assert view["unready_seats"] == []


def test_view_seats_carry_player_names():
    """等待房间从 seats[].name 拿名称；没报名称与掉线后都是 None。"""
    lobby = make_lobby(capacity=3)
    lobby.join("host", name="甲")
    lobby.join("b")

    view = lobby.view()

    assert [seat["name"] for seat in view["seats"]] == ["甲", None, None]

    lobby.leave("host")
    assert lobby.view()["seats"][0]["name"] is None


def test_reserved_host_seat_is_only_assignable_by_claim():
    lobby = Lobby(capacity=3, reserve_host=True)

    assert lobby.join("远程甲") == 2
    assert lobby.join("远程乙") == 3
    # seat 1 预留给开房者，按连接顺序不会被抢走。
    assert lobby.occupied_seats == (2, 3)

    assert lobby.claim_host("Host") == 1
    assert lobby.occupied_seats == (1, 2, 3)


def test_claim_moves_existing_connection_to_host_seat():
    lobby = Lobby(capacity=3, reserve_host=True)
    lobby.join("Host")

    assert lobby.claim_host("Host") == 1
    assert lobby.occupied_seats == (1,)
    assert lobby.is_ready("Host") is True


def test_claim_rejects_second_host_or_non_reserved_room():
    lobby = Lobby(capacity=3, reserve_host=True)
    lobby.claim_host("Host")
    with pytest.raises(LobbyError, match="已被认领"):
        lobby.claim_host("冒充者")

    plain = Lobby(capacity=2)
    with pytest.raises(LobbyError, match="未预留"):
        plain.claim_host("某人")


def test_lobby_is_pure_model_without_socket_or_pygame_imports():
    imported = set()
    for node in ast.walk(ast.parse(inspect.getsource(lobby_module))):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])

    assert "socket" not in imported
    assert "pygame" not in imported
