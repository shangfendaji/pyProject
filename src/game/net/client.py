"""客户端：连接 Host、发送意图、接收并解析广播。

客户端不做任何结算：只把玩家意图编码成帧发给 Host，把收到的广播交给回调，
由渲染层展示；对端关闭连接时触发 on_disconnect，v1 提示重开本局。
帧格式与消息约定见 game.net.protocol 与 game.net.server。
"""

from __future__ import annotations

import socket
import threading

from game.net import protocol
from game.net.event_popup import EVENT_ACK, EVENT_CONFIRM

INTENT = "intent"
READY = "ready"
START = "start"
HELLO = "hello"
CLAIM_HOST = "claim_host"
CREATE_CHARACTER = "create_character"
DISCONNECT_REASON = "与 Host 的连接已断开，请重开本局"

_RECV_SIZE = 4096

# 建连超时（秒）：目标不可达时不要按系统默认（Windows 约 21 秒）干等，
# 菜单会在这段时间里完全卡住，玩家只能强杀进程。
CONNECT_TIMEOUT = 5.0


class ClientError(RuntimeError):
    """客户端错误：未连接、重复连接或发送失败。"""


class Client:
    """TCP 客户端：一条连接 + 一个后台接收线程。

    on_broadcast: 收到任意一条已解码指令（broadcast 快照或 error 提示）时调用。
    on_disconnect: 与 Host 的连接断开时调用，参数是给玩家看的原因。
    """

    def __init__(
        self,
        host="127.0.0.1",
        port=0,
        *,
        on_broadcast=None,
        on_disconnect=None,
    ):
        self.host = host
        self.port = port
        self._on_broadcast = on_broadcast
        self._on_disconnect = on_disconnect
        self._sock = None
        self._reader = None
        self._send_lock = threading.Lock()
        self._lifecycle_lock = threading.Lock()
        self._closed = threading.Event()

    # ---- 生命周期 ----

    def connect(self, claim_token=None, name=None):
        """连接 Host，先发入房消息，再开始后台接收广播。

        入房消息决定 seat：普通玩家发 ``hello`` 由服务器按顺序分配；
        开房者传 ``claim_token`` 发 ``claim_host`` 认领预留的 seat 1。
        ``name`` 非空时随入房消息一起发（玩家名称，服务器开局写回角色）。
        一个实例一次生命周期：close() 或断线之后不能再 connect()，
        需要重连请新建实例。
        """
        with self._lifecycle_lock:
            if self._closed.is_set():
                raise ClientError("客户端已关闭，需新建实例")
            if self._sock is not None:
                raise ClientError("客户端已连接")

        sock = socket.create_connection((self.host, self.port), timeout=CONNECT_TIMEOUT)
        # 建连超时只用于握手；连上后恢复阻塞读，后台接收线程不该被 5 秒打断。
        sock.settimeout(None)

        with self._lifecycle_lock:
            # 建连期间可能已被 close()，别再挂上一个永远不会被读的连接。
            if self._closed.is_set():
                self._close_socket(sock)
                raise ClientError("客户端已关闭，需新建实例")
            self._sock = sock
        if claim_token is None:
            handshake = {"type": HELLO}
        else:
            handshake = {"type": CLAIM_HOST, "token": claim_token}
        if name:
            handshake["name"] = name
        self.send_message(handshake)
        self._reader = threading.Thread(
            target=self._read_loop, args=(sock,), name="game-client-recv", daemon=True
        )
        self._reader.start()
        return self

    def close(self):
        """主动断开（不触发 on_disconnect，避免提示重开）。"""
        with self._lifecycle_lock:
            if self._closed.is_set():
                return
            self._closed.set()
            sock, self._sock = self._sock, None
        if sock is not None:
            self._close_socket(sock)
        thread, self._reader = self._reader, None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.0)

    @property
    def connected(self):
        return self._sock is not None and not self._closed.is_set()

    # ---- 发送 ----

    def send_intent(self, intent):
        """把一条玩家意图发给 Host（只发送，不结算）。"""
        if not isinstance(intent, dict):
            raise ClientError("意图必须是对象")
        self.send_message({"type": INTENT, "intent": intent})

    def send_message(self, message):
        """发送一条带 ``type`` 的消息（准备 / 开局等非对局意图）。"""
        if not isinstance(message, dict) or "type" not in message:
            raise ClientError("消息必须是带 type 的对象")
        sock = self._sock
        if sock is None or self._closed.is_set():
            raise ClientError("未连接 Host")
        data = protocol.encode_message(message)
        with self._send_lock:
            try:
                sock.sendall(data)
            except OSError as exc:
                self._disconnect(DISCONNECT_REASON)
                raise ClientError("发送消息失败，连接已断开") from exc

    def send_ready(self, ready=True):
        """准备 / 取消准备（Host 始终视为准备）。"""
        self.send_message({"type": READY, "ready": bool(ready)})

    def send_start(self):
        """请求开局（仅 Host 有效，服务器会校验准备状态）。"""
        self.send_message({"type": START})

    def send_event_confirm(self, event_id=None):
        """事件描述弹窗「确定（掷骰）」；只有触发者能发，掷骰由 Host 执行。"""
        message = {"type": EVENT_CONFIRM}
        if event_id is not None:
            message["event_id"] = event_id
        self.send_message(message)

    def send_event_ack(self, event_id=None):
        """事件结果弹窗「确定」；全员确认后 Host 关闭弹窗、继续回合。"""
        message = {"type": EVENT_ACK}
        if event_id is not None:
            message["event_id"] = event_id
        self.send_message(message)

    def send_create_character(self, role, attributes, weapon=None, skills=(),
                              spells=()):
        """准备阶段的角色创建：只发构筑内容。

        座位由服务器按「连接 ↔ seat」推导、名称取大厅的「seat → name」，
        消息里不重复带 ``seat`` / ``name``（协议见 spec 3.6）。``weapon`` 传
        ``None`` 表示徒手。
        """
        self.send_message(
            {
                "type": CREATE_CHARACTER,
                "role": role,
                "attributes": dict(attributes),
                "weapon": weapon,
                "skills": list(skills),
                "spells": list(spells),
            }
        )

    # ---- 接收 ----

    def _read_loop(self, sock):
        buffer = b""
        try:
            while not self._closed.is_set():
                try:
                    chunk = sock.recv(_RECV_SIZE)
                except OSError:
                    break
                if not chunk:
                    break
                buffer += chunk
                while b"\n" in buffer:
                    frame, buffer = buffer.split(b"\n", 1)
                    try:
                        message = protocol.decode_stream(frame + b"\n")[0]
                    except protocol.ProtocolError:
                        self._disconnect("收到无法解析的广播帧，请重开本局")
                        return
                    self._emit(message)
        finally:
            if not self._closed.is_set():
                self._disconnect(DISCONNECT_REASON)

    def _emit(self, message):
        callback = self._on_broadcast
        if callback is not None:
            callback(message)

    def _disconnect(self, reason):
        with self._lifecycle_lock:
            if self._closed.is_set():
                return
            self._closed.set()
            sock, self._sock = self._sock, None
        if sock is not None:
            self._close_socket(sock)
        callback = self._on_disconnect
        if callback is not None:
            callback(reason)

    @staticmethod
    def _close_socket(sock):
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            sock.close()
        except OSError:
            pass
