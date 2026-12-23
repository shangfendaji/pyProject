"""权威服务器：统一结算 AI、骰子、伤害与胜负并广播结果。

Host 兼任服务器：一条 TCP 连接一个客户端，帧格式见 game.net.protocol
（一行一条 JSON 指令）。客户端只发意图，服务器把意图交给已注入依赖
（事件引擎 / 战斗结算适配器 / 地图数据）的 GameSession 结算，再把广播快照
发给所有客户端；敌人 AI 与骰子只在服务器执行，客户端不自行结算。

消息约定：
- 客户端 → 服务器：``{"type": "intent", "intent": {...}}``（intent 形状同 GameSession.step）
- 服务器 → 客户端：状态机的 broadcast 快照（欢迎快照含 ``your_seat``），
  或 ``{"type": "error", "message": "..."}``
- 客户端刚连上时，服务器先补发一条当前对局快照（欢迎广播），让它立刻能渲染状态
- 入房握手 ``hello`` / ``claim_host`` 可带 ``name``（玩家名称），服务器按
  「seat → name」记进大厅，开局时写回该 seat 的角色 ``name``

座位与意图隔离：服务器用 `game.lobby.Lobby` 维护「连接 ↔ seat」映射（第一个
连入的是 Host，固定 seat 1，其余按连接顺序 2/3/4）；处理意图时校验来源连接的
seat 是否等于当前回合的 ``current_seat``，不符回 error「不是你的回合」且状态不变。
"""

from __future__ import annotations

import secrets
import socket
import threading

from game import config
from game.character import PlayerCharacter
from game.lobby import HOST_SEAT, MAX_PLAYERS, MIN_PLAYERS, Lobby, LobbyError
from game.net import event_popup, protocol
from game.save import SaveManager
from game.session import SessionError

DEFAULT_MAX_CLIENTS = 4

INTENT = "intent"
ERROR = "error"

# v1.1 准备协议的消息类型（见 docs/specs/shangfendaji/主界面与联机准备.md）。
READY = "ready"
START = "start"
HELLO = "hello"
CLAIM_HOST = "claim_host"
# v1.4 角色创建：客户端提交构筑，服务器广播「已创建」（spec 3.6）。
CREATE_CHARACTER = "create_character"
CHARACTER_CREATED = "character_created"
LOBBY = "lobby"
STARTED = "started"
GAME_OVER = "game_over"

# 房间模式（v1.4 读档入口）：new=新开游戏，load=按玩家名称从存档恢复角色。
MODE_NEW = "new"
MODE_LOAD = "load"

_RECV_SIZE = 4096
# 玩家名称上限：名称是存档检索键（按名恢复角色），超长直接拒绝而不静默截断。
MAX_NAME_LENGTH = 32


class Server:
    """TCP 权威服务器：接收意图、驱动状态机、广播结果。"""

    def __init__(
        self,
        session,
        host="127.0.0.1",
        port=0,
        *,
        max_clients=DEFAULT_MAX_CLIENTS,
        require_start=False,
        reserve_host=False,
        host_token=None,
        load_save=False,
        save_manager=None,
    ):
        if max_clients < 1:
            raise ValueError("max_clients 至少为 1")
        self.session = session
        self.host = host
        self.port = port
        self.max_clients = max_clients
        # load_save：读档房——开局前按玩家名称从存档找回角色（#72）。
        self.load_save = bool(load_save)
        self.save_manager = save_manager
        # require_start：开局前拒绝对局意图（正式房间由 host_game 打开）。
        # 单人调试房没有准备阶段，自动关闭门禁。
        players = list(getattr(session, "players", []))
        single = len(players) < MIN_PLAYERS
        capacity = 1 if single else min(len(players), MAX_PLAYERS)
        self.require_start = require_start and not single
        # 大厅负责「连接 ↔ seat」与准备状态；容量/开局人数下限与对局角色数对齐。
        self.lobby = Lobby(
            capacity=capacity,
            min_players=1 if single else MIN_PLAYERS,
            reserve_host=reserve_host,
        )
        self.host_token = (
            host_token or (secrets.token_hex(8) if reserve_host else None)
        )

        self._listener = None
        self._accept_thread = None
        self._clients = []
        self._closed = threading.Event()
        # 三把锁互不嵌套争用：_state_lock 保护 _clients/大厅，_turn_lock 串行化状态机
        # 结算，_event_lock 保护事件弹窗。需要同时持有时按 _turn_lock → _state_lock →
        # _event_lock 的顺序；事件处理器先取 _state_lock 快照座位，再取 _event_lock。
        self._state_lock = threading.Lock()
        self._turn_lock = threading.Lock()
        # 已创建角色的 seat → 职业：随座位释放一起清除（与准备状态同生命周期）。
        self._created = {}
        # 事件弹窗：_event_settle 是 Host 掷骰的结算回调。
        self._event_lock = threading.Lock()
        self.event_popup = event_popup.EventPopup()
        self._event_settle = None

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

            # 满员也要先读掉客户端的入房消息再拒绝：直接 close 会让未读数据
            # 触发 RST，客户端可能读不到「房间已满」而只看到断开。
            threading.Thread(
                target=self._serve_client,
                args=(conn, not full),
                name="game-server-client",
                daemon=True,
            ).start()

    def _serve_client(self, conn, admitted=True):
        """先等入房消息（hello / claim_host）确定 seat，再处理后续消息。"""
        buffer = b""
        joined = False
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
                    if not joined:
                        if not admitted:
                            self._reject(conn, "房间已满，无法加入")
                            return
                        joined = self._handle_join(conn, message)
                        if not joined:
                            return
                        continue
                    self._handle_message(conn, message)
        except OSError:
            pass
        finally:
            self._drop(conn)

    def _handle_join(self, conn, message):
        """处理入房消息：``hello`` 按顺序分配 seat，``claim_host`` 认领 seat 1。

        两条消息都可带可选字段 ``name``（玩家名称），记进大厅的 seat → name，
        开局时写回角色；非字符串视为坏消息直接拒绝。其它消息类型不看 ``name``。
        """
        kind = message.get("type")
        if kind not in (CLAIM_HOST, HELLO):
            self._reject(conn, "请先加入房间（hello / claim_host）")
            return False
        name, error = self._join_name(message)
        seat = None
        if error is None:
            if kind == CLAIM_HOST:
                if not self._host_token_matches(message.get("token")):
                    error = (
                        "该房间未预留 Host 座位"
                        if self.host_token is None
                        else "无效的 Host 令牌"
                    )
                else:
                    with self._state_lock:
                        try:
                            seat = self.lobby.claim_host(conn, name)
                        except LobbyError as exc:
                            error = str(exc)
            else:
                with self._state_lock:
                    try:
                        seat = self.lobby.join(conn, name)
                    except LobbyError as exc:
                        error = str(exc)
        if error is not None:
            self._reject(conn, error)
            return False
        self._send_welcome(conn, seat)
        # 新玩家加入后把大厅状态广播给已在房间的人（新玩家从欢迎快照里取）。
        self.broadcast(self._lobby_message(), exclude=conn)
        return True

    @staticmethod
    def _join_name(message):
        """取入房消息里的玩家名称：缺省或全空白返回 None，非法返回错误文本。

        长度上限见 ``MAX_NAME_LENGTH``：名称会作为存档检索键，超长直接拒绝，
        静默截断会让 UI 显示的名字与存档键对不上。
        """
        name = message.get("name")
        if name is not None and not isinstance(name, str):
            return None, "name 需为字符串"
        name = (name or "").strip()
        if len(name) > MAX_NAME_LENGTH:
            return None, f"name 过长（最多 {MAX_NAME_LENGTH} 个字符）"
        return name or None, None

    def _host_token_matches(self, token):
        if self.host_token is None or not isinstance(token, str):
            return False
        return secrets.compare_digest(
            token.encode("utf-8"), self.host_token.encode("utf-8")
        )

    def _handle_message(self, conn, message):
        kind = message.get("type")
        if kind == READY:
            self._handle_ready(conn, message)
            return
        if kind == START:
            self._handle_start(conn)
            return
        if kind == CREATE_CHARACTER:
            self._handle_create_character(conn, message)
            return
        if kind == event_popup.EVENT_CONFIRM:
            self._handle_event_confirm(conn, message)
            return
        if kind == event_popup.EVENT_ACK:
            self._handle_event_ack(conn, message)
            return
        if kind != INTENT:
            self._send(
                conn,
                {"type": ERROR, "message": f"未知消息类型：{kind}"},
            )
            return
        intent = message.get("intent")
        if not isinstance(intent, dict):
            self._send(conn, {"type": ERROR, "message": "intent 必须是对象"})
            return

        with self._turn_lock:
            if self.require_start and not self.lobby.started:
                self._send(conn, {"type": ERROR, "message": "对局尚未开始"})
                return
            # 结果弹窗「确定」是纯展示操作：所有玩家都能点，不受回合座位限制。
            ack_result = (
                intent.get("type") == "action"
                and intent.get("action") == "ack_result"
            )
            if (
                not ack_result
                and self.lobby.seat_of(conn) != self.session.current_seat
            ):
                # 意图隔离：只有当前回合座位的连接能结算，且不改任何状态。
                self._send(conn, {"type": ERROR, "message": "不是你的回合"})
                return
            try:
                result = self.session.step(intent)
            except SessionError as exc:
                self._send(conn, {"type": ERROR, "message": str(exc)})
                return
            self.broadcast(result)

    # ---- 准备协议 ----

    def _handle_ready(self, conn, message):
        error = None
        with self._state_lock:
            if self.lobby.seat_of(conn) is None:
                error = "未加入房间"
            elif self.lobby.started:
                error = "对局已开始"
            else:
                self.lobby.set_ready(conn, bool(message.get("ready", True)))
        if error is not None:
            self._send(conn, {"type": ERROR, "message": error})
            return
        self.broadcast(self._lobby_message())

    def _handle_start(self, conn):
        error = None
        seats = None
        # 与意图结算共用 _turn_lock：写回角色名时不让并发的 step 插进来。
        with self._turn_lock:
            with self._state_lock:
                if self.lobby.seat_of(conn) != HOST_SEAT:
                    error = "只有 Host 可以开局"
                elif self.lobby.player_count != len(
                    getattr(self.session, "players", [])
                ):
                    error = (
                        "人数与对局角色不一致："
                        f"房间 {self.lobby.player_count} 人，"
                        f"角色 {len(getattr(self.session, 'players', []))} 人"
                    )
                else:
                    missing = self._uncreated_seats()
                    if missing:
                        # spec 3.6：未创建的座位不能开局（读档命中存档的座位算已就绪）。
                        error = f"还有玩家未创建角色：seat {missing[0]}"
                    else:
                        try:
                            seats = self.lobby.start()
                        except LobbyError as exc:
                            error = str(exc)
                        else:
                            # 开局后、started 广播前把入房名称写回角色，快照即带新名字。
                            self._apply_seat_names(seats)
            if error is None and self.load_save:
                # 读档房：按名恢复角色也放在 _turn_lock 内，广播前完成替换。
                self._restore_characters(seats)
        if error is not None:
            self._send(conn, {"type": ERROR, "message": error})
            return
        self.broadcast(
            {
                "type": STARTED,
                "seats": list(seats),
                "message": "对局开始",
            }
        )

    def _seat_name(self, seat):
        """该 seat 的玩家名称：入房没报名称时补默认值「玩家N」。

        名称既是竖卡标题、也是存档检索键，还是角色创建时写进角色的名字。
        缺省名称会让该玩家连创建角色都做不了（3.6 要求消息不带 name、只能
        取大厅里的名称），所以服务端统一兜底成「玩家N」——与地图默认角色名
        一致，留空入房的体验和「报了一个默认名」相同。
        """
        return self.lobby.name_of(seat) or f"玩家{seat}"

    def _apply_seat_names(self, seats):
        """把「seat → name」写回对应 seat 的角色（没报名称的写默认「玩家N」）。"""
        players = list(getattr(self.session, "players", []))
        for seat in seats:
            name = self._seat_name(seat)
            for player in players:
                if getattr(player, "seat", None) == seat:
                    player.name = name
                    break

    # ---- 角色创建（v1.4，spec 3.2 / 3.6）----

    def _handle_create_character(self, conn, message):
        """准备阶段提交角色构筑：校验 → 替换该 seat 角色 → 广播 ``character_created``。

        座位按「连接 ↔ seat」推导、名称取大厅的「seat → name」，消息里带的
        ``seat`` / ``name`` 一概不看（与 intent 同一条隔离规则）。拒绝情形与
        文案见 spec 3.6；出错只回该连接，状态不变。
        """
        error = None
        role = None
        with self._turn_lock:
            with self._state_lock:
                seat = self.lobby.seat_of(conn)
                started = self.lobby.started
                name = self._seat_name(seat) if seat is not None else None
                created = seat is not None and seat in self._created
                if seat is None:
                    error = "请先加入房间（hello / claim_host）"
                elif started:
                    error = "对局已开始"
                elif self.load_save and self._seat_has_save(seat):
                    error = "该名称已有存档，无需创建"
                elif created:
                    error = "本座位已创建角色"
                else:
                    error, role = self._create_character(seat, name, message)
        if error is not None:
            self._send(conn, {"type": ERROR, "message": error})
            return
        self.broadcast(
            {"type": CHARACTER_CREATED, "seat": seat, "role": role, "name": name}
        )

    def _create_character(self, seat, name, message):
        """按 3.6 校验构筑并替换该 seat 的角色；返回 (错误文本, 职业)。

        调用方需持有 ``_turn_lock``（与状态机结算串行）和 ``_state_lock``。
        """
        role = message.get("role")
        if not isinstance(role, str) or role not in config.ROLES:
            return f"未知职业：{role}", None
        attributes = message.get("attributes")
        if not isinstance(attributes, dict):
            return "属性不合法：attributes 必须是对象", None
        try:
            PlayerCharacter.validate_attributes(attributes)
        except ValueError as exc:
            return str(exc), None
        weapon = message.get("weapon")
        if weapon is not None and (
            not isinstance(weapon, str) or weapon not in config.WEAPONS
        ):
            return f"未知武器：{weapon}", None
        for key, label, loader in (
            ("skills", "技能", config.skills_for_role),
            ("spells", "法术", config.spells_for_role),
        ):
            requested = message.get(key)
            if requested is None:
                requested = []
            if not isinstance(requested, list):
                return f"{label}须为数组", None
            available = {entry["id"] for entry in loader(role)}
            for ability_id in requested:
                if ability_id not in available:
                    return f"该职业没有{label}：{ability_id}", None

        # 保留建局时的出生点；构造即满资源（HP/体力/魔力都是上限）。
        player = PlayerCharacter(
            name, role, seat, attributes=dict(attributes), weapon=weapon
        )
        for index, current in enumerate(list(self.session.players)):
            if getattr(current, "seat", None) != seat:
                continue
            player.x, player.y = current.x, current.y
            self.session.players[index] = player
            break
        # 会话按角色算过首回合移动力，替换角色后同步（与读档恢复同一处理）。
        move_points = getattr(self.session, "move_points", None)
        if isinstance(move_points, dict):
            move_points[seat] = player.move
        # 勾选的技能/法术随消息上送并校验；角色模型还没有这两个字段（角色模型票），
        # 未落地前 combat / session 按职业全量可用项结算。
        self._created[seat] = role
        return None, role

    def _uncreated_seats(self):
        """占用但还没创建角色的 seat（调用方需持有 ``_state_lock``）。

        读档房里本连接名称命中存档的 seat 算已就绪（开局按名恢复，spec 3.5）。
        没报名称的座位不阻塞开局：这类座位不参与名称相关的校验（默认角色直接
        入场），但等待房间仍会给它展示创建入口，玩家愿意也可以先建好。
        """
        missing = []
        for seat in self.lobby.occupied_seats:
            if not self.lobby.name_of(seat):
                continue
            if seat in self._created:
                continue
            if self.load_save and self._seat_has_save(seat):
                continue
            missing.append(seat)
        return missing

    @property
    def room_mode(self):
        return MODE_LOAD if self.load_save else MODE_NEW

    def _save_manager(self):
        if self.save_manager is None:
            self.save_manager = SaveManager()
        return self.save_manager

    def _restore_characters(self, seats):
        """读档房：按「seat → name」找回存档角色并替换该 seat 的新角色。

        只恢复角色构筑（职业 / 属性 / 武器 / 名称）：旧对局的血量、体力、魔力、
        位置与撤离状态不适用于新图与新的回合上下文，恢复后按满资源、本图出生点
        进入新对局。名称未命中存档的 seat 保留新角色（新名新建）。
        """
        manager = self._save_manager()
        players = list(getattr(self.session, "players", []))
        for index, player in enumerate(players):
            seat = getattr(player, "seat", None)
            if seat not in seats:
                continue
            # 没报名称的座位不会命中存档（默认名「玩家N」只用于展示与新建）。
            if not self.lobby.name_of(seat):
                continue
            saved = manager.find_by_name(self._seat_name(seat))
            if saved is None:
                continue
            saved.seat = seat
            saved.x, saved.y = player.x, player.y
            saved.evacuated = False
            saved.down = False
            saved.hp = saved.max_hp
            saved.stamina = saved.max_stamina
            saved.mana = saved.max_mana
            self.session.players[index] = saved
            # 会话构造时按新建角色算过首回合移动力，恢复后同步为存档角色的移动力。
            move_points = getattr(self.session, "move_points", None)
            if isinstance(move_points, dict):
                move_points[seat] = saved.move

    def _seat_has_save(self, seat):
        """该 seat 的玩家名称在存档中是否存在（只有读档房会查存档）。

        没报名称的座位按「没命中存档」处理：默认名只用于展示与新建，
        不去旧存档里翻「玩家N」。
        """
        if not self.load_save or seat is None:
            return False
        if not self.lobby.name_of(seat):
            return False
        return self._save_manager().find_by_name(self._seat_name(seat)) is not None

    def _lobby_view(self):
        """大厅视图 + 房间模式 + 每个座位的角色创建状态。

        ``seats[].created``：已收到 ``character_created``（spec 3.6 的唯一事实源）；
        ``seats[].has_save``：读档房里该名称能按名恢复，等待房间据此显示
        「待创建 / 已创建 / 已恢复」三态；
        ``seats[].role``：该 seat 当前角色职业——创建角色后就是玩家选的职业，
        等待房间据此选对应立绘（不能按座位顺序套默认角色）。
        """
        with self._state_lock:
            view = self.lobby.view()
            created = dict(self._created)
            roles = {
                getattr(player, "seat", None): getattr(player, "role", None)
                for player in getattr(self.session, "players", [])
            }
        view["mode"] = self.room_mode
        for entry in view["seats"]:
            entry["created"] = entry["seat"] in created
            entry["has_save"] = self._seat_has_save(entry["seat"])
            if entry["occupied"]:
                entry["role"] = roles.get(entry["seat"])
        return view

    def _lobby_message(self):
        """当前大厅状态（座位占用、准备情况与房间模式），广播给房间内所有客户端。"""
        return {"type": LOBBY, **self._lobby_view()}

    # ---- 事件弹窗（两段式） ----

    def open_event_prompt(
        self,
        event_id,
        *,
        title="",
        description="",
        branches=None,
        trigger_seat=None,
        settle=None,
    ):
        """由 Host 侧在事件触发时打开描述弹窗并广播 ``event_prompt``。

        settle: 触发者确认后由 Host 掷骰的结算回调，返回结果字段
        （``text`` / ``roll`` / ``success`` / ``outcome`` / ``outcome_label``）。
        谢诗祺的两段式结算落地后只替换这个回调，消息与状态机不变。
        """
        with self._event_lock:
            message = self.event_popup.open(
                event_id,
                title=title,
                description=description,
                branches=branches,
                trigger_seat=trigger_seat,
            )
            self._event_settle = settle
        self.broadcast(message)
        return message

    def _handle_event_confirm(self, conn, message):
        """触发者确定掷骰：校验座位 → Host 结算 → 广播 ``event_result``。"""
        with self._state_lock:
            seat = self.lobby.seat_of(conn)
            seats = self.lobby.occupied_seats
        if seat is None:
            self._send(conn, {"type": ERROR, "message": "未加入房间"})
            return
        error = None
        confirmed = None
        result_message = None
        with self._event_lock:
            try:
                confirmed = self.event_popup.confirm(seat, message.get("event_id"))
                if not callable(self._event_settle):
                    raise event_popup.PopupError("事件结算未接入")
                try:
                    payload = self._event_settle()
                except SessionError as exc:  # 结算失败不改弹窗状态，触发者重试即可
                    error = f"事件结算失败：{exc}"
                else:
                    result_message = self.event_popup.set_result(payload, seats)
            except event_popup.PopupError as exc:
                error = str(exc)
        if error is not None:
            self._send(conn, {"type": ERROR, "message": error})
            return
        self.broadcast(confirmed)
        self.broadcast(result_message)

    def _handle_event_ack(self, conn, message):
        """结果弹窗「确定」：全员确认后广播 ``event_close`` 并清除弹窗。"""
        with self._state_lock:
            seat = self.lobby.seat_of(conn)
        if seat is None:
            self._send(conn, {"type": ERROR, "message": "未加入房间"})
            return
        error = None
        closed = None
        with self._event_lock:
            try:
                if self.event_popup.ack(seat, message.get("event_id")):
                    closed = self.event_popup.close_message()
                    self.event_popup.clear()
            except event_popup.PopupError as exc:
                error = str(exc)
        if error is not None:
            self._send(conn, {"type": ERROR, "message": error})
            return
        if closed is not None:
            self.broadcast(closed)

    # ---- 发送 ----

    def _send_welcome(self, conn, seat=None):
        """新客户端连上后补发当前对局快照、大厅状态与它自己的 seat。

        与意图广播共用 _turn_lock，避免与结算中的广播交错写同一连接。
        """
        snapshot = getattr(self.session, "snapshot", None)
        if snapshot is None:
            return
        message = dict(snapshot())
        if seat is not None:
            message["your_seat"] = seat
        message["lobby"] = self._lobby_view()
        # 读档房：告诉本连接它的名称能否从存档恢复，决定是否跳过角色创建。
        message["has_save"] = self._seat_has_save(seat)
        with self._turn_lock:
            self._send(conn, message)

    def broadcast(self, message, *, exclude=None):
        """把一条指令发给所有客户端（服务器不保存随机源状态，只发结算快照）。"""
        data = protocol.encode_message(message)
        with self._state_lock:
            clients = [conn for conn in self._clients if conn is not exclude]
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

    def _reject(self, conn, message="房间已满，无法加入"):
        with self._state_lock:
            if conn in self._clients:
                self._clients.remove(conn)
        try:
            conn.sendall(protocol.encode_message({"type": ERROR, "message": message}))
        except OSError:
            pass
        finally:
            self._close_socket(conn)

    # ---- 连接管理 ----

    def _drop(self, conn):
        host_left = False
        changed = False
        seat = None
        with self._state_lock:
            if conn not in self._clients:
                return
            self._clients.remove(conn)
            seat = self.lobby.leave(conn)
            if seat is not None:
                # 创建状态与准备状态同生命周期：座位释放就清除。
                self._created.pop(seat, None)
            changed = seat is not None
            host_left = seat == HOST_SEAT
        self._close_socket(conn)
        # 掉线者不再参与弹窗确认：触发者离开直接关闭，结果态下少一个人等。
        event_closed = None
        if seat is not None:
            with self._event_lock:
                event_closed = self.event_popup.drop_seat(seat)
        if host_left:
            self.broadcast({"type": GAME_OVER, "message": "Host 已离开，本局结束"})
        elif changed:
            self.broadcast(self._lobby_message())
        if event_closed is not None:
            self.broadcast(event_closed)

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
