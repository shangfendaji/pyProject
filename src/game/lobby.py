"""大厅准备状态机（纯模型，不依赖 socket / pygame）。

联机房间在「对局开始」之前的身份与准备状态都收敛在这里：连接按建立顺序
获得 seat（第一个连入的是 Host，固定 seat 1；其余 2/3/4），Host 视为始终
准备，其余玩家可准备 / 取消准备；全员准备且人数在 2–4 之间才允许开局。
入房消息带的玩家名称按「seat → name」一起记下，开局后由服务器写回角色。
准备阶段有人掉线时该 seat 回到未分配、准备状态与名称清除，其他人不受影响。
"""

from __future__ import annotations

HOST_SEAT = 1
MIN_PLAYERS = 2
MAX_PLAYERS = 4


class LobbyError(RuntimeError):
    """大厅操作不合法：满员、未加入、未满足开局条件等。"""


class Lobby:
    """一间房间在准备阶段的连接 / 座位 / 准备状态。"""

    def __init__(self, capacity=MAX_PLAYERS, *, min_players=MIN_PLAYERS, reserve_host=False):
        if not 1 <= capacity <= MAX_PLAYERS:
            raise ValueError(f"房间人数上限需在 1–{MAX_PLAYERS} 之间：{capacity}")
        if not 1 <= min_players <= capacity:
            raise ValueError(
                f"开局人数下限需在 1–{capacity} 之间：{min_players}"
            )
        self.capacity = capacity
        # min_players：开局人数下限（正式房间 2 人，单人调试房 1 人）。
        self.min_players = min_players
        # reserve_host：seat 1 留给开房者认领（claim_host），不按连接顺序自动分配。
        self.reserve_host = reserve_host
        self.started = False
        self._seats = {}
        self._conns = {}
        self._ready = set()
        # seat → 玩家名称（入房消息带 name 才有），随 seat 一起释放。
        self._names = {}

    # ---- 连接与座位 ----

    def join(self, conn, name=None):
        """分配 seat：普通房间第一个连入的是 Host（seat 1），其余按顺序 2/3/4。

        预留 Host 座位（``reserve_host``）的房间跳过 seat 1，等开房者用
        `claim_host` 认领，避免远程玩家抢先拿到 Host 身份。``name`` 是玩家
        入房消息里带的名称，随 seat 记下（纯模型，不做 trim / 校验，空值不记）。
        """
        if self.started:
            raise LobbyError("对局已开始")
        if conn in self._conns:
            return self._conns[conn]
        seat = self._next_seat()
        if seat is None:
            raise LobbyError("房间已满")
        self._seats[seat] = conn
        self._conns[conn] = seat
        self._set_name(seat, name)
        if seat == HOST_SEAT:
            # Host 始终准备。
            self._ready.add(seat)
        return seat

    def claim_host(self, conn, name=None):
        """开房者认领预留的 seat 1（已在其他 seat 的连接会被挪到 seat 1）。"""
        if not self.reserve_host:
            raise LobbyError("该房间未预留 Host 座位")
        if self.started:
            raise LobbyError("对局已开始")
        if HOST_SEAT in self._seats:
            raise LobbyError("Host 座位已被认领")
        current = self._conns.get(conn)
        if current is None and len(self._seats) >= self.capacity:
            raise LobbyError("房间已满")
        if current is not None:
            del self._seats[current]
            self._ready.discard(current)
            self._names.pop(current, None)
        self._seats[HOST_SEAT] = conn
        self._conns[conn] = HOST_SEAT
        self._set_name(HOST_SEAT, name)
        self._ready.add(HOST_SEAT)
        return HOST_SEAT

    def _next_seat(self):
        """返回最小的空 seat；预留 Host 座位时跳过 seat 1；满员返回 None。"""
        for seat in range(1, self.capacity + 1):
            if seat == HOST_SEAT and self.reserve_host:
                continue
            if seat not in self._seats:
                return seat
        return None

    def leave(self, conn):
        """掉线 / 退出：释放 seat 与准备状态，返回原 seat；未加入返回 None。"""
        seat = self._conns.pop(conn, None)
        if seat is None:
            return None
        del self._seats[seat]
        self._ready.discard(seat)
        self._names.pop(seat, None)
        return seat

    def seat_of(self, conn):
        return self._conns.get(conn)

    def conn_of(self, seat):
        return self._seats.get(seat)

    def name_of(self, seat):
        """该 seat 玩家入房时报的名称；没报过（或座位空着）返回 None。"""
        return self._names.get(seat)

    def _set_name(self, seat, name):
        if name:
            self._names[seat] = name
        else:
            self._names.pop(seat, None)

    @property
    def host_connected(self):
        return HOST_SEAT in self._seats

    @property
    def player_count(self):
        return len(self._seats)

    @property
    def occupied_seats(self):
        return tuple(sorted(self._seats))

    @property
    def ready_seats(self):
        return tuple(sorted(self._ready))

    @property
    def missing_seats(self):
        """仍空着的 seat（准备界面用来提示「缺 seat N」）。"""
        return tuple(
            seat for seat in range(1, self.capacity + 1) if seat not in self._seats
        )

    @property
    def unready_seats(self):
        return tuple(seat for seat in sorted(self._seats) if seat not in self._ready)

    # ---- 准备 ----

    def set_ready(self, conn, ready=True):
        """切换准备状态并返回切换后的状态；Host 始终准备，传 False 也不取消。"""
        seat = self._require_seat(conn)
        if seat == HOST_SEAT:
            self._ready.add(seat)
            return True
        if ready:
            self._ready.add(seat)
        else:
            self._ready.discard(seat)
        return seat in self._ready

    def is_ready(self, conn):
        seat = self._conns.get(conn)
        return seat is not None and seat in self._ready

    # ---- 开局 ----

    def can_start(self):
        """全员准备、人数达到下限、Host 在场且尚未开局时才可开局。"""
        if self.started or not self.host_connected:
            return False
        if not self.min_players <= self.player_count <= MAX_PLAYERS:
            return False
        return all(seat in self._ready for seat in self._seats)

    def start(self):
        """开局：不满足条件抛 LobbyError（带原因），成功返回参战 seat 列表。"""
        if self.started:
            raise LobbyError("对局已开始")
        if not self.host_connected:
            raise LobbyError("Host 不在房间")
        if self.player_count < self.min_players:
            raise LobbyError(
                f"人数不足，至少需要 {self.min_players} 名玩家"
            )
        if self.unready_seats:
            seats = "、".join(f"seat {seat}" for seat in self.unready_seats)
            raise LobbyError(f"还有玩家未准备：{seats}")
        self.started = True
        return tuple(sorted(self._seats))

    def view(self):
        """准备界面 / 广播用的只读快照。

        ``seats[].name`` 是该 seat 玩家入房时报的名称（没报为 ``None``），
        等待房间据此显示竖卡标题。
        """
        return {
            "capacity": self.capacity,
            "started": self.started,
            "can_start": self.can_start(),
            "seats": [
                {
                    "seat": seat,
                    "occupied": seat in self._seats,
                    "ready": seat in self._ready,
                    "name": self._names.get(seat),
                }
                for seat in range(1, self.capacity + 1)
            ],
            "missing_seats": list(self.missing_seats),
            "unready_seats": list(self.unready_seats),
        }

    def _require_seat(self, conn):
        seat = self._conns.get(conn)
        if seat is None:
            raise LobbyError("连接未加入大厅")
        return seat
