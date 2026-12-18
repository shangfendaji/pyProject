"""权威服务器：统一结算 AI、骰子、伤害与胜负并广播结果。

Host 兼任服务器：一条 TCP 连接一个客户端，帧格式见 game.net.protocol
（一行一条 JSON 指令）。客户端只发意图，服务器把意图交给已注入依赖
（事件引擎 / 战斗结算适配器 / 地图数据）的 GameSession 结算，再把广播快照
发给所有客户端；敌人 AI 与骰子只在服务器执行，客户端不自行结算。

消息约定：
- 客户端 → 服务器：``{"type": "intent", "intent": {...}}``（intent 形状同 GameSession.step）
- 服务器 → 客户端：状态机的 broadcast 快照，或 ``{"type": "error", "message": "..."}``
- 客户端刚连上时，服务器先补发一条当前对局快照（欢迎广播），让它立刻能渲染状态
"""

from __future__ import annotations

import socket
import threading

from game.net import protocol
from game.session import SessionError

DEFAULT_MAX_CLIENTS = 4

INTENT = "intent"
ERROR = "error"

_RECV_SIZE = 4096


class Server:
    """TCP 权威服务器：接收意图、驱动状态机、广播结果。"""

    def __init__(
        self,
        session,
        host="127.0.0.1",
        port=0,
        *,
        max_clients=DEFAULT_MAX_CLIENTS,
    ):
        if max_clients < 1:
            raise ValueError("max_clients 至少为 1")
        self.session = session
        self.host = host
        self.port = port
        self.max_clients = max_clients

        self._listener = None
        self._accept_thread = None
        self._clients = []
        self._closed = threading.Event()
        # _state_lock 保护 _clients；_turn_lock 串行化状态机结算，避免并发意图交错。
        self._state_lock = threading.Lock()
        self._turn_lock = threading.Lock()

    # ---- 生命周期 ----

    def start(self):
        """绑定端口、开始监听并接受客户端连接。

        一个实例一次生命周期：stop() 之后不能再 start()，需要重启请新建实例。
        """
        if self._closed.is_set():
            raise RuntimeError("服务器已停止，不能重复启动")
        if self._listener is not None:
            raise RuntimeError("服务器已启动")
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind((self.host, self.port))
        listener.listen()
        self.host, self.port = listener.getsockname()[:2]
        self._listener = listener
        self._accept_thread = threading.Thread(
            target=self._accept_loop, name="game-server-accept", daemon=True
        )
        self._accept_thread.start()
        return self

    def stop(self):
        """关闭监听与全部客户端连接（可重复调用；停止后实例不可再启动）。"""
        if self._closed.is_set():
            return
        self._closed.set()
        listener, self._listener = self._listener, None
        if listener is not None:
            try:
                listener.close()
            except OSError:
                pass

        with self._state_lock:
            clients, self._clients = self._clients, []
        for conn in clients:
            self._close_socket(conn)

        thread, self._accept_thread = self._accept_thread, None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.0)

    @property
    def client_count(self):
        with self._state_lock:
            return len(self._clients)

    # ---- 接收与结算 ----

    def _accept_loop(self):
        while not self._closed.is_set():
            listener = self._listener
            if listener is None:
                return
            try:
                conn, _ = listener.accept()
            except OSError:
                return
            if self._closed.is_set():
                self._close_socket(conn)
                return

            with self._state_lock:
                full = len(self._clients) >= self.max_clients
                if not full:
                    self._clients.append(conn)
            if full:
                self._reject(conn)
                continue

            threading.Thread(
                target=self._serve_client,
                args=(conn,),
                name="game-server-client",
                daemon=True,
            ).start()

    def _serve_client(self, conn):
        self._send_welcome(conn)
        buffer = b""
        try:
            while not self._closed.is_set():
                chunk = conn.recv(_RECV_SIZE)
                if not chunk:
                    return
                buffer += chunk
                while b"\n" in buffer:
                    frame, buffer = buffer.split(b"\n", 1)
                    try:
                        message = protocol.decode_stream(frame + b"\n")[0]
                    except protocol.ProtocolError as exc:
                        self._send(conn, {"type": ERROR, "message": f"协议错误：{exc}"})
                        return
                    self._handle_message(conn, message)
        except OSError:
            pass
        finally:
            self._drop(conn)

    def _handle_message(self, conn, message):
        if message.get("type") != INTENT:
            self._send(
                conn,
                {"type": ERROR, "message": f"未知消息类型：{message.get('type')}"},
            )
            return
        intent = message.get("intent")
        if not isinstance(intent, dict):
            self._send(conn, {"type": ERROR, "message": "intent 必须是对象"})
            return

        with self._turn_lock:
            try:
                result = self.session.step(intent)
            except SessionError as exc:
                self._send(conn, {"type": ERROR, "message": str(exc)})
                return
            self.broadcast(result)

    # ---- 发送 ----

    def _send_welcome(self, conn):
        """新客户端连上后补发当前对局快照，让它立刻能渲染状态。

        与意图广播共用 _turn_lock，避免与结算中的广播交错写同一连接。
        """
        snapshot = getattr(self.session, "snapshot", None)
        if snapshot is None:
            return
        with self._turn_lock:
            self._send(conn, snapshot())

    def broadcast(self, message):
        """把一条指令发给所有客户端（服务器不保存随机源状态，只发结算快照）。"""
        data = protocol.encode_message(message)
        with self._state_lock:
            clients = list(self._clients)
        for conn in clients:
            try:
                conn.sendall(data)
            except OSError:
                self._drop(conn)

    def _send(self, conn, message):
        try:
            conn.sendall(protocol.encode_message(message))
        except OSError:
            self._drop(conn)

    def _reject(self, conn):
        try:
            conn.sendall(
                protocol.encode_message({"type": ERROR, "message": "房间已满，无法加入"})
            )
        except OSError:
            pass
        finally:
            self._close_socket(conn)

    # ---- 连接管理 ----

    def _drop(self, conn):
        with self._state_lock:
            if conn not in self._clients:
                return
            self._clients.remove(conn)
        self._close_socket(conn)

    @staticmethod
    def _close_socket(conn):
        try:
            conn.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            conn.close()
        except OSError:
            pass
