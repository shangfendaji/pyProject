"""入口：pygame 主循环（单机 / 联机）与控制台回退。

单机模式用状态机直驱：`game.ui.render` 把状态机广播的快照画成画面，
`game.ui.input` 把键鼠操作翻译成玩家意图，再交给本地
`game.session.GameSession` 结算——与 `net/server.py` 跑的是同一份状态机，
没有第二份对局逻辑。

联机模式由 Host 开房（`--host`）并运行权威服务器，其他玩家用 `--join`
加入；Host 自己也以客户端身份连进房间，和远程客户端走同一条
「发意图 → Host 结算 → 收广播」的路径，同样没有逻辑分叉。

地图来自 `game.board.load_map`（`data/maps/<章节>.json`，调查点由事件数据的
``position`` 绑定），角色按 seat 顺序落在出生点上。没有图形环境时用
``--console`` 走控制台适配器（`run_single` / `run_online`），它复用同一套
状态机、意图解析与地图，只是把渲染/输入换成文本。

无参数启动先进入 pygame 主菜单（`game.menu`）：单机 / 创建房间 / 加入房间
三个流程分别接到既有的 `run_ui(LocalController(...))`、`host_game` 与
`run_online_ui`，命令行参数与菜单走的是同一套入口，不产生第二份对局逻辑。
"""

from __future__ import annotations

import argparse
import os
import random
import sys
import threading

from game import board, config
from game import menu as menu_module
from game.character import PlayerCharacter
from game.combat import CombatResolver
from game.event import EventEngine
from game.lobby import HOST_SEAT
from game.net.client import Client, ClientError
from game.net.server import (
    CHARACTER_CREATED,
    ERROR,
    GAME_OVER,
    LOBBY,
    STARTED,
    Server,
)
from game.save import SaveManager
from game.session import (
    PHASE_COMBAT,
    PHASE_OVER,
    GameSession,
    SessionError,
)
from game.ui import input as ui_input
from game.ui import creation as ui_creation
from game.ui import popup as ui_popup
from game.ui import render as ui_render

DEFAULT_CHAPTER = "chapter1"
DEFAULT_PORT = 8765

# 图形界面的帧率与窗口标题。
FPS = 30

# 开房时监听全部网卡，局域网内其他机器才能加入。
HOST_BIND = "0.0.0.0"
LOCAL_HOST = "127.0.0.1"

# seat 序 → 职业：1 战士、2 游侠、3 法师、4 医师（同 config.ROLES 定义顺序）。
ROLE_ORDER = tuple(config.ROLES)

QUIT = "quit"

HELP_TEXT = (
    "指令：move <x> <y>（走到相邻格）、investigate（调查当前格）、"
    "confirm（确认检定）、attack <敌人序号>、heal/revive <seat>、"
    "skill <技能id> [目标序号|队友seat]、spell <法术id> [目标序号|队友seat]、"
    "end（结束回合）、quit（退出）"
)


def build_players(count=2):
    """按 seat 序生成 count 名角色（默认 2 人，最多 4 人）。"""
    if not 1 <= count <= len(ROLE_ORDER):
        raise ValueError(f"玩家人数需在 1–{len(ROLE_ORDER)} 之间：{count}")
    return [
        PlayerCharacter(f"玩家{seat}", ROLE_ORDER[seat - 1], seat)
        for seat in range(1, count + 1)
    ]


def build_local_session(
    chapter=DEFAULT_CHAPTER, player_count=2, *, rng=None, chapter_map=None
):
    """装配一局本地对局：真实地图 + 事件引擎 + 战斗结算。

    角色按 seat 顺序落在 `chapter_map.spawn_points` 上；地图传入时复用，
    否则按章节加载 `data/maps/<章节>.json`。
    """
    rng = rng or random.Random()
    chapter_map = chapter_map if chapter_map is not None else board.load_map(chapter)
    players = build_players(player_count)
    if len(players) > len(chapter_map.spawn_points):
        raise ValueError(
            f"出生点不足：{chapter} 只有 {len(chapter_map.spawn_points)} 个出生点，"
            f"无法容纳 {len(players)} 名玩家"
        )
    for player, (x, y) in zip(players, chapter_map.spawn_points):
        player.x, player.y = x, y

    return GameSession(
        chapter_id=chapter,
        cells=chapter_map.cells,
        players=players,
        event_engine=EventEngine(chapter, rng=rng),
        resolver=CombatResolver(rng),
        rng=rng,
    )


# ---- 文本适配器（控制台回退）----


def parse_intent(command):
    """一行控制台输入 → 状态机意图；无法识别返回 None，quit 返回 QUIT。"""
    parts = command.split()
    if not parts:
        return None
    head, *args = parts
    if head in ("quit", "exit", "q"):
        return QUIT
    if head == "move" and len(args) == 2:
        try:
            x, y = (int(arg) for arg in args)
        except ValueError:
            return None
        return {"type": "move", "path": [[x, y]]}
    if head == "investigate":
        return {"type": "action", "action": "investigate"}
    if head in ("confirm", "ok"):
        # v1.4 两段式检定：确认后掷骰结算。
        return {"type": "action", "action": "confirm_check"}
    if head == "attack" and len(args) == 1:
        try:
            target = int(args[0])
        except ValueError:
            return None
        return {"type": "action", "action": "attack", "target": target}
    if head in ("heal", "revive") and len(args) == 1:
        try:
            target = int(args[0])
        except ValueError:
            return None
        return {"type": "action", "action": head, "target": target}
    if head in config.ABILITY_ACTIONS and args:
        # v1.4：技能/法术。形如 `skill power_strike 0`（目标序号）或
        # `spell cure_wounds 2`（队友 seat）；同一数字同时写两个键，
        # 由状态机按条目 kind 取对应字段。不给目标则只对 target_self 条目有效。
        intent = {
            "type": "action",
            "action": head,
            config.ABILITY_ACTIONS[head]["id_key"]: args[0],
        }
        if len(args) > 1:
            if not args[1].lstrip("-").isdigit():
                return None
            intent["target"] = int(args[1])
            intent["target_seat"] = int(args[1])
        return intent
    if head == "end":
        return {"type": "end_turn"}
    return None


def parse_address(text, default_port=DEFAULT_PORT):
    """解析 `<ip>` 或 `<ip>:<port>`；缺省端口用 default_port。仅支持 IPv4。"""
    host, sep, port = text.rpartition(":")
    if not sep:
        return text, default_port
    return host, int(port)


def render_view(view, write):
    """把状态机广播快照渲染成文本。"""
    write(f"—— {view['phase']} ——")
    pending = view.get("pending_check")
    if pending:
        title = pending.get("title", pending.get("event_id", ""))
        write(f"！ 等待确认：「{title}」—— 输入 confirm 掷骰，end 放弃")
    if view["phase"] == PHASE_COMBAT:
        for enemy in view["enemies"]:
            state = "倒地" if enemy["down"] else f"HP {enemy['hp']}/{enemy['max_hp']}"
            boss = "（Boss）" if enemy["boss"] else ""
            write(f"  [{enemy['index']}] {enemy['name']}{boss} {state}")
    for player in view["players"]:
        state = "倒地" if player["downed"] else f"HP {player['hp']}/{player['max_hp']}"
        write(
            f"  seat {player['seat']} {player['name']} 位置 {tuple(player['pos'])}"
            f" 移动力 {player['move_points']} {state}"
        )
    for entry in view.get("log", []):
        write(f"  · {entry}")
    if view["phase"] == PHASE_OVER:
        # 文案与图形结束页共用 end_detail，避免两处各自拼一套。
        detail = ui_render.end_detail(view)
        suffix = f"（{detail}）" if detail else ""
        write(f"对局结束：{view['outcome']}{suffix}")


def format_lobby(view):
    """把大厅快照排成一行文本（控制台与图形提示共用）。"""
    labels = []
    for seat in view.get("seats", []):
        if seat.get("occupied"):
            mark = "已准备" if seat.get("ready") else "未准备"
        else:
            mark = "空缺"
        labels.append(f"seat {seat.get('seat')}：{mark}")
    tail = "（可开局）" if view.get("can_start") else ""
    return "房间：" + "，".join(labels) + tail


def run_single(session, *, read, write):
    """单机控制台主循环：渲染快照 → 读取意图 → 驱动状态机。"""
    write(f"{config.GAME_NAME} v{config.VERSION} 单机模式（控制台）")
    write(HELP_TEXT)
    render_view(session.snapshot(), write)

    while session.phase != PHASE_OVER:
        line = read()
        if line is None:
            return
        command = line.strip()
        if not command:
            continue
        if command == "help":
            write(HELP_TEXT)
            continue
        intent = parse_intent(command)
        if intent == QUIT:
            return
        if intent is None:
            write(f"无法识别：{command}；{HELP_TEXT}")
            continue
        try:
            view = session.step(intent)
        except SessionError as exc:
            write(f"非法操作：{exc}")
            continue
        render_view(view, write)


def run_online(address, *, read, write, claim_token=None, name=None):
    """联机控制台主循环：指令发给 Host 结算，Host 广播由接收线程渲染。

    与单机共用 `parse_intent` / `render_view` / `HELP_TEXT`，只是会话从本地
    状态机换成「发意图 + 收广播」。合法性与阶段约束全由 Host 的状态机判定，
    客户端不自行拦截。`claim_token` 用于开房者认领 Host 座位，`name` 是玩家
    名称（随握手发出）。返回是否成功加入过房间。
    """
    lock = threading.Lock()
    done = threading.Event()

    def emit(text):
        with lock:
            write(text)

    def on_broadcast(message):
        kind = message.get("type")
        if kind == ERROR:
            emit(f"Host 提示：{message.get('message', '')}")
            return
        if kind == GAME_OVER:
            emit(message.get("message", "本局结束"))
            done.set()
            return
        if kind == STARTED:
            seats = "、".join(str(seat) for seat in message.get("seats", []))
            emit(f"对局开始（参战 seat：{seats}）")
            return
        if kind == LOBBY:
            emit(format_lobby(message))
            return
        seat = message.get("your_seat")
        if seat is not None:
            emit(f"你的座位：seat {seat}")
        if "lobby" in message:
            emit(format_lobby(message["lobby"]))
        lines = []
        render_view(message, lines.append)
        with lock:
            for line in lines:
                write(line)
        if message.get("phase") == PHASE_OVER:
            done.set()

    def on_disconnect(reason):
        emit(f"连接断开：{reason}")
        done.set()

    client = Client(
        address[0], address[1], on_broadcast=on_broadcast, on_disconnect=on_disconnect
    )
    try:
        client.connect(claim_token=claim_token, name=name)
    except OSError as exc:
        write(f"连接 Host 失败：{exc}")
        return False
    emit(f"已加入房间 {address[0]}:{address[1]}")
    emit(HELP_TEXT)
    emit("联机指令：ready（准备）、unready（取消准备）、start（仅 Host 开局）")

    try:
        while not done.is_set():
            line = read()
            if line is None:
                break
            command = line.strip()
            if not command:
                continue
            if command == "help":
                emit(HELP_TEXT)
                continue
            if command in ("ready", "unready", "start"):
                try:
                    if command == "start":
                        client.send_start()
                    else:
                        client.send_ready(command == "ready")
                except ClientError as exc:
                    emit(f"发送失败：{exc}")
                    break
                continue
            intent = parse_intent(command)
            if intent == QUIT:
                break
            if intent is None:
                emit(f"无法识别：{command}；{HELP_TEXT}")
                continue
            try:
                client.send_intent(intent)
            except ClientError as exc:
                emit(f"发送失败：{exc}")
                break
    finally:
        client.close()
    return True


# ---- pygame 主循环 ----


# F5 调试样例：不依赖地图上的调查点，直接用一份固定检定走完两段式弹窗。
DEBUG_POPUP_ID = "DEBUG_CHECK"
DEBUG_POPUP_TITLE = "古老石碑（调试样例）"
DEBUG_POPUP_DESCRIPTION = (
    "石碑上刻着难辨的符文……F5 打开的调试样例，用来检查两段式弹窗。"
)
DEBUG_POPUP_DEFINITION = {
    "on_success": {"message": "你读懂了符文，队伍恢复了 6 HP。（调试样例）"},
    "on_failure": {"message": "符文反噬，你受到了 2 点伤害。（调试样例）"},
}


class LocalController:
    """单机控制器：意图直接交给本地状态机，快照本地更新。

    ``create_character=True``（单机开局与 ``--single``）时先显示角色创建页，
    确认后用自建角色替换 seat 1；对局中的弃确认检定同步成两段式事件弹窗，
    F5 还能打开一份样例弹窗，显式检查描述 → 掷骰 → 结果 → 确认。
    """

    def __init__(self, session, chapter_map, *, create_character=False):
        self.session = session
        self.chapter_map = chapter_map
        self.view = session.snapshot()
        self.notice = ""
        self.expanded_cards = set()
        # 角色创建页：草稿是纯本地状态；确认后替换 seat 1 的角色，
        # 「返回」= 单机没有等待房间可回，跳过创建直接用默认角色进图。
        self.creation_draft = (
            ui_creation.CharacterDraft(session.players[0].name)
            if create_character and session.players
            else None
        )
        self.creation_done = False
        # 事件弹窗（客户端视图）：单机由状态机的两段式状态派生。
        self.popup = None
        self._demo_popup = False

    @property
    def creation_active(self):
        """是否还在角色创建页（run_ui 据此优先画创建页）。"""
        return self.creation_draft is not None and not self.creation_done

    def dispatch(self, intent):
        if intent is None:
            return
        if intent.get("type") == "ui":
            self._handle_ui_intent(intent)
            return
        if intent.get("type") == "create_character":
            self._finish_creation()
            return
        self.notice = ""
        try:
            self.view = self.session.step(intent)
        except SessionError as exc:
            self.notice = f"非法操作：{exc}"
        self._sync_popup()

    def open_debug_popup(self):
        """F5：打开样例两段式弹窗，显式走完描述 → 掷骰 → 结果 → 确认。"""
        if self.popup is not None or self.view.get("phase") == PHASE_OVER:
            return
        self._demo_popup = True
        self.popup = ui_popup.prompt_popup(
            {
                "event_id": DEBUG_POPUP_ID,
                "title": DEBUG_POPUP_TITLE,
                "description": DEBUG_POPUP_DESCRIPTION,
                "trigger_seat": self._own_seat(),
            },
            DEBUG_POPUP_DEFINITION,
        )

    def _own_seat(self):
        """单机第 1 名玩家（人类玩家）的座位；没有角色时按 seat 1。"""
        if not self.session.players:
            return 1
        return self.session.players[0].seat

    def _finish_creation(self):
        """确认创建：用草稿构筑替换 seat 1 的角色，并同步首回合移动力。"""
        draft = self.creation_draft
        if draft is None or self.creation_done:
            return
        try:
            payload = draft.payload()
        except ValueError as exc:
            self.notice = f"创建角色：{exc}"
            return
        if not self.session.players:
            self.creation_done = True
            return
        current = self.session.players[0]
        player = PlayerCharacter(
            draft.name or current.name,
            payload["role"],
            current.seat,
            attributes=dict(payload["attributes"]),
            weapon=payload["weapon"],
        )
        player.x, player.y = current.x, current.y
        self.session.players[0] = player
        if isinstance(self.session.move_points, dict):
            self.session.move_points[player.seat] = player.move
        self.creation_done = True
        self.view = self.session.snapshot()
        self.notice = f"角色已创建：{payload['role']}"

    def _sync_popup(self):
        """按状态机的 pending_check / pending_result 更新弹窗视图。"""
        if self._demo_popup:
            return
        result = getattr(self.session, "pending_result", None)
        pending = getattr(self.session, "pending_check", None)
        if result:
            self.popup = ui_popup.result_popup(result)
        elif pending:
            self.popup = ui_popup.prompt_popup(
                pending, self._event_definition(pending.get("event_id"))
            )
        else:
            self.popup = None

    def _event_definition(self, event_id):
        """调查点事件定义（描述态结果表的原文来源）；取不到时返回 None。"""
        engine = getattr(self.session, "event_engine", None)
        getter = getattr(engine, "get", None)
        if not callable(getter) or not event_id:
            return None
        try:
            return getter(event_id)
        except KeyError:
            return None

    def _confirm_popup(self):
        """描述态「确定（掷骰）」：样例弹窗直接出结果，真实事件交给状态机掷骰。"""
        if self.popup is None:
            return
        if self._demo_popup:
            self._show_demo_result()
            return
        if self.session.pending_check is None:
            return
        try:
            self.view = self.session.step(
                {"type": "action", "action": "confirm_check"}
            )
        except SessionError as exc:
            self.notice = f"非法操作：{exc}"
        self._sync_popup()

    def _ack_popup(self):
        """结果态「确定」：关闭弹窗（单机只有本机玩家，不需要等待其他人）。"""
        if self.popup is None:
            return
        if self._demo_popup:
            self._demo_popup = False
            self.popup = None
            return
        clear = getattr(self.session, "clear_pending_result", None)
        if callable(clear):
            clear()
        self._sync_popup()

    def _cancel_popup(self):
        """Esc：样例/结果态直接收起；描述态的真实检定按既有规则放弃（结束回合）。"""
        if self.popup is None:
            return
        if self._demo_popup or self.session.pending_check is None:
            self._ack_popup()
            return
        try:
            self.view = self.session.step({"type": "end_turn"})
        except SessionError as exc:
            self.notice = f"非法操作：{exc}"
        self._sync_popup()

    def _show_demo_result(self):
        """样例弹窗的固定掷骰结果：d20=15 + 感知 2 = 17 对抗 DC 12（成功）。"""
        self.popup = ui_popup.result_popup(
            {
                "event_id": DEBUG_POPUP_ID,
                "title": DEBUG_POPUP_TITLE,
                "trigger_seat": self._own_seat(),
                "roll": {
                    "die": "d20",
                    "value": 15,
                    "modifier": 2,
                    "total": 17,
                    "dc": 12,
                    "attribute": "感知",
                },
                "success": True,
                "outcome": "success",
                "outcome_label": "成功",
                "text": "你读懂了符文，队伍恢复了 6 HP。（调试样例）",
            }
        )

    def _handle_ui_intent(self, intent):
        """纯界面动作：信息卡展开、角色创建页与事件弹窗都不进状态机。"""
        action = intent.get("action")
        if action == "toggle_card":
            _toggle_expanded_card(self.expanded_cards, intent.get("seat"))
            return
        draft = self.creation_draft
        if draft is not None and not self.creation_done:
            if action == "create_adjust":
                draft.adjust(intent.get("attribute"), int(intent.get("delta", 1)))
            elif action == "create_role":
                draft.select_role(intent.get("role"))
            elif action == "create_toggle_skill":
                draft.toggle_skill(intent.get("skill_id"))
            elif action == "create_toggle_spell":
                draft.toggle_spell(intent.get("spell_id"))
            elif action == "create_back":
                self.creation_done = True
                self.notice = "已跳过创建，使用默认角色"
            return
        if action == "event_confirm":
            self._confirm_popup()
        elif action == "event_cancel":
            self._cancel_popup()
        elif action == "event_ack":
            self._ack_popup()

    def poll(self):
        """单机没有外部事件源。"""

    def close(self):
        """单机没有需要关闭的连接。"""


class RemoteController:
    """联机控制器：意图发给 Host，广播由接收线程写回快照（加锁）。

    广播里带 ``chapter`` 时按章节在本地重新加载地图（客户端不结算，
    只用它画棋盘）。``view`` 为 None 表示还没收到 Host 的快照。
    断线后 ``finished`` 置真：本局结束、不再接受输入，只保留提示并等待关窗。
    """

    def __init__(self, chapter_map, client=None):
        self.chapter_map = chapter_map
        self.client = client
        self.view = None
        self.notice = "已加入房间，等待 Host 快照…"
        self.finished = False
        self.seat = None
        self.lobby_view = None
        self.expanded_cards = set()
        # 角色创建页：草稿是纯本地状态；closed 记录玩家点了「返回」（可点自己的
        # 竖卡再进来）；收到 character_created 后页面自动收起（spec 3.6）。
        self.creation_draft = None
        self.creation_closed = False
        # 事件弹窗：联机同样由 Host 广播的 pending_check / pending_result 驱动。
        # 之前只有单机控制器维护 popup，联机客户端永远不弹窗，而 Host 的
        # 状态机在 pending_check 期间拒绝一切其它意图 → 对局卡死。
        self.popup = None
        self._lock = threading.Lock()

    def connect(self, address, *, client_factory=Client, claim_token=None, name=None):
        """建立连接并挂上广播/断线回调；失败抛 OSError（由入口提示）。

        `claim_token` 非空时以 Host 身份认领 seat 1；`name` 是主菜单输入的
        玩家名称，随握手一起发出（空值不发送）。
        """
        self.client = client_factory(
            address[0],
            address[1],
            on_broadcast=self.on_broadcast,
            on_disconnect=self.on_disconnect,
        )
        self.client.connect(claim_token=claim_token, name=name)
        return self

    def dispatch(self, intent):
        if intent is None or self.client is None:
            return
        if intent.get("type") == "ui":
            # 纯界面动作（如展开信息卡、角色创建页 ±）只在本地生效，不发给 Host。
            self._handle_ui_intent(intent)
            return
        try:
            # 大厅的 ready / start / 角色创建是顶层消息（各自有发送方法），
            # 其余才是对局意图（包进 {"type":"intent",...}）。
            kind = intent.get("type")
            if kind == "ready":
                self.client.send_ready(bool(intent.get("ready", True)))
            elif kind == "start":
                self.client.send_start()
            elif kind == "create_character":
                self.send_create_character()
            else:
                self.client.send_intent(intent)
        except ClientError as exc:
            with self._lock:
                self.notice = f"发送失败：{exc}"

    def send_create_character(self):
        """提交角色创建草稿（属性没分配完时只提示，不发必然被拒绝的消息）。"""
        draft = self.creation_draft
        if draft is None:
            return
        try:
            payload = draft.payload()
        except ValueError as exc:
            with self._lock:
                self.notice = f"创建角色：{exc}"
            return
        client = self.client
        if client is None:
            return
        try:
            client.send_create_character(**payload)
        except ClientError as exc:
            with self._lock:
                self.notice = f"发送失败：{exc}"

    def _handle_ui_intent(self, intent):
        """纯界面动作：展开收起信息卡、角色创建页的属性/职业/勾选/返回。"""
        action = intent.get("action")
        if action == "toggle_card":
            with self._lock:
                _toggle_expanded_card(self.expanded_cards, intent.get("seat"))
            return
        if action == "event_confirm":
            # 描述弹窗「确定（掷骰）」：两段式检定的第二段由 Host 结算。
            self.dispatch({"type": "action", "action": "confirm_check"})
            return
        if action == "event_cancel":
            # Esc 放弃检定：与单机同规则，结束本回合（Host 会清掉 pending_check）。
            self.dispatch({"type": "end_turn"})
            return
        if action == "event_ack":
            # 结果弹窗只关掉本机这一份，同时通知 Host 清掉 pending_result，
            # 否则下一次广播会把同一个弹窗重新推回来（表现为「一直弹出」）。
            with self._lock:
                self.popup = None
            self.dispatch({"type": "action", "action": "ack_result"})
            return
        draft = self.creation_draft
        if draft is None:
            return
        if action == "create_adjust":
            draft.adjust(intent.get("attribute"), int(intent.get("delta", 1)))
        elif action == "create_role":
            draft.select_role(intent.get("role"))
        elif action == "create_toggle_skill":
            draft.toggle_skill(intent.get("skill_id"))
        elif action == "create_toggle_spell":
            draft.toggle_spell(intent.get("spell_id"))
        elif action == "create_back":
            self.creation_closed = True
        elif action == "open_creation":
            self.creation_closed = False

    def _sync_popup(self):
        """联机：按 Host 广播的 pending_check / pending_result 维护弹窗视图。

        与 `LocalController._sync_popup` 同源：联机不在本地结算，弹窗数据只能
        来自广播快照，所以读 `self.view` 而不是本地 session。
        """
        view = self.view or {}
        result = view.get("pending_result")
        pending = view.get("pending_check")
        if result:
            self.popup = ui_popup.result_popup(result)
        elif pending:
            self.popup = ui_popup.prompt_popup(pending)
        else:
            self.popup = None

    def poll(self):
        """广播由 on_broadcast / on_disconnect 回调写入，无需轮询。"""

    def on_broadcast(self, message):
        kind = message.get("type")
        if kind == ERROR:
            with self._lock:
                self.notice = f"Host 提示：{message.get('message', '')}"
            return
        if kind == GAME_OVER:
            with self._lock:
                self.notice = message.get("message", "本局结束")
                self.finished = True
            return
        if kind == STARTED:
            with self._lock:
                self.notice = "对局开始"
                if self.lobby_view is not None:
                    self.lobby_view = {**self.lobby_view, "started": True}
            return
        if kind == CHARACTER_CREATED:
            self._mark_character_created(message)
            return
        if kind == LOBBY:
            with self._lock:
                self.lobby_view = message
                self.notice = format_lobby(message)
            return
        chapter_map = self.chapter_map
        chapter = message.get("chapter")
        if chapter and chapter != chapter_map.chapter_id:
            try:
                chapter_map = board.load_map(chapter)
            except board.BoardError as exc:
                # 接收线程不能因为坏地图数据而中断，提示后继续用旧地图渲染。
                with self._lock:
                    self.notice = f"无法加载地图：{exc}"
                return
        with self._lock:
            self.chapter_map = chapter_map
            self.view = message
            self.lobby_view = message.get("lobby", self.lobby_view)
            if message.get("your_seat") is not None:
                self.seat = message["your_seat"]
            self.notice = ""
            # 只有对局快照会带 phase；大厅/角色等消息不要动弹窗。
            if message.get("phase") is not None:
                self._sync_popup()

    def _mark_character_created(self, message):
        """竖卡切到「已创建」并记下玩家选了哪个职业；自己的创建界面随之收起。

        ``role`` 必须一起写回：大厅广播只在加入/准备/掉线时发，创建角色只广播
        ``character_created``，不补这一笔的话竖卡会一直用建局时的默认职业选立绘。
        """
        seat = message.get("seat")
        role = message.get("role")
        with self._lock:
            if self.lobby_view is not None:
                seats = [
                    {**entry, "created": True, "role": role or entry.get("role")}
                    if entry.get("seat") == seat
                    else entry
                    for entry in self.lobby_view.get("seats", [])
                ]
                self.lobby_view = {**self.lobby_view, "seats": seats}
            if seat == self.seat:
                self.notice = f"角色已创建：{role}"
            else:
                self.notice = f"seat {seat} 已创建角色：{role}"

    def on_disconnect(self, reason):
        with self._lock:
            self.notice = f"连接断开：{reason}（本局结束，可关闭窗口）"
            self.finished = True

    def close(self):
        if self.client is not None:
            self.client.close()


def _toggle_expanded_card(expanded_cards, seat):
    """展开/收起右侧信息卡（纯本地状态；两个控制器共用）。"""
    if seat in expanded_cards:
        expanded_cards.discard(seat)
    else:
        expanded_cards.add(seat)


def _load_pygame():
    """延迟 import pygame：没有图形环境时给出可操作的提示。"""
    # SDL2 默认不弹输入法候选窗；名称输入要支持中文，必须在 SDL 初始化前
    # 打开这个 hint（环境变量是 SDL_SetHint 的启动期入口）。
    os.environ.setdefault("SDL_IME_SHOW_UI", "1")
    try:
        import pygame
    except ImportError as exc:
        raise RuntimeError(
            "未安装 pygame，无法启动图形界面；可改用 --console 控制台模式"
        ) from exc
    return pygame


def _open_window(pygame, layout):
    screen = pygame.display.set_mode((layout.width, layout.height))
    return screen, ui_render.PygameCanvas(screen)


def _next_events(pygame, pump):
    return pump() if pump is not None else pygame.event.get()


def _handle_event(pygame, controller, chapter_map, layout, event):
    """把一条 pygame 事件转成意图并交给控制器；返回是否继续主循环。"""
    if event.type == pygame.QUIT:
        return False
    # 结束页 Esc 不直接退进程，让 handle_key 拦截成 over→quit；
    # 检定待确认时也不退出，交给 handle_key 转成「放弃检定」。
    if event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
        view = getattr(controller, "view", None) or {}
        if view.get("phase") != PHASE_OVER and not view.get("pending_check"):
            return False
    if getattr(controller, "finished", False):
        # 断线后本局结束：不再把输入发给 Host，只保留提示并等待关窗。
        return True
    if event.type == pygame.KEYDOWN and event.key == pygame.K_F5:
        # 调试入口：单机控制器可打开样例两段式弹窗（联机控制器没有该入口）。
        opener = getattr(controller, "open_debug_popup", None)
        if callable(opener):
            opener()
            return True
    your_seat = getattr(controller, "seat", None)
    intent = None
    if event.type == pygame.KEYDOWN:
        intent = ui_input.handle_key(
            pygame.key.name(event.key),
            controller.view,
            chapter_map,
            layout=layout,
            your_seat=your_seat,
        )
    elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
        intent = ui_input.handle_click(
            event.pos,
            controller.view,
            chapter_map,
            layout=layout,
            your_seat=your_seat,
        )
    # 结束页意图：拦截，不传给 session.step（session 不认识 type=over）
    if intent and intent.get("type") == "over":
        controller._over_action = intent.get("action")
        return True
    controller.dispatch(intent)
    return True


def _handle_lobby_event(pygame, controller, lobby, layout, event):
    """大厅阶段的事件：只用大厅自己的输入入口（ready / start）。"""
    if event.type == pygame.QUIT:
        return False
    if event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
        return False
    if getattr(controller, "finished", False):
        return True
    your_seat = getattr(controller, "seat", None)
    if event.type == pygame.KEYDOWN and pygame.key.name(event.key).lower() == "r":
        seat = ui_render.lobby_seat(lobby, your_seat)
        if seat is not None and your_seat != HOST_SEAT:
            controller.dispatch({"type": "ready", "ready": not seat.get("ready")})
        return True
    if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
        intent = ui_input.handle_lobby_click(
            event.pos, lobby, layout=layout, your_seat=your_seat
        )
        if intent and intent.get("type") == "ui":
            _handle_lobby_ui_intent(controller, intent)
            return True
        controller.dispatch(intent)
    return True


def _handle_lobby_ui_intent(controller, intent):
    """大厅纯界面动作：复制房间码到剪贴板，失败只提示不中断。"""
    if intent.get("action") != "copy_room":
        return
    room_code = _room_code(controller)
    try:
        import pygame
        pygame.scrap.init()
        pygame.scrap.put(pygame.SCRAP_TEXT, room_code.encode("utf-8"))
    except Exception as exc:
        controller.notice = f"复制失败：{exc}"
        return
    controller.notice = f"已复制房间码：{room_code}"


def _room_code(controller):
    """等待房间展示 / 复制的房间码（Host 的 ip:port）。

    Host 自己是通过 127.0.0.1 连进本机服务器的，展示给其他人时应给出局域网 IP。
    局域网 IP 只在第一次算（缓存），避免每帧都去查一次网卡。
    """
    client = getattr(controller, "client", None)
    host = getattr(client, "host", None)
    port = getattr(client, "port", None)
    if not host or not port:
        return "—"
    if host in (LOCAL_HOST, "localhost"):
        host = _lan_ip_cached() or host
    return f"{host}:{port}"


_lan_ip_cache = {}


def _lan_ip():
    """本机的局域网 IP（取不到时返回 None）。"""
    import socket

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            return sock.getsockname()[0]
    except OSError:
        try:
            return socket.gethostbyname(socket.gethostname())
        except OSError:
            return None


def _lan_ip_cached():
    """``_lan_ip`` 的缓存包装：等待房间每帧都要画房间码，不重复查网卡。"""
    if "ip" not in _lan_ip_cache:
        _lan_ip_cache["ip"] = _lan_ip()
    return _lan_ip_cache["ip"]


def _unstarted_lobby(controller):
    """控制器当前尚未开局的大厅快照；还没进房间或已开局时返回 None。"""
    lobby = getattr(controller, "lobby_view", None)
    if not lobby or lobby.get("started"):
        return None
    return lobby


def _creation_draft(controller, lobby):
    """需要走角色创建时返回草稿，否则返回 None。

    已创建（``character_created``）/ 读档已恢复（``has_save``）都不显示创建页；
    玩家点过「返回」时先不显示，再点自己「待创建」的竖卡即可进来（草稿状态
    保留）。没报名称的座位用服务器同一个兜底名「玩家N」建角色。
    """
    seat = getattr(controller, "seat", None)
    entry = ui_render.lobby_seat(lobby, seat) if seat is not None else None
    if entry is None or not entry.get("occupied"):
        return None
    if entry.get("created") or entry.get("has_save"):
        return None
    if getattr(controller, "creation_closed", False):
        return None
    draft = getattr(controller, "creation_draft", None)
    if draft is None:
        draft = ui_creation.CharacterDraft(ui_render.lobby_seat_name(entry))
        controller.creation_draft = draft
    return draft


def _handle_create_event(pygame, controller, draft, layout, event):
    """角色创建页事件：点击 → 界面动作；Esc 返回等待房间、回车提交创建。"""
    if event.type == pygame.QUIT:
        return False
    if getattr(controller, "finished", False):
        return True
    if event.type == pygame.KEYDOWN:
        if event.key == pygame.K_ESCAPE:
            controller.dispatch({"type": "ui", "action": "create_back"})
        elif event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            controller.dispatch({"type": "create_character"})
        return True
    if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
        controller.dispatch(
            ui_input.handle_create_click(event.pos, draft, layout=layout)
        )
    return True


def _handle_popup_event(pygame, controller, popup, layout, event):
    """事件弹窗页事件：点底部按钮 / Enter 确认；Esc 收起弹窗而不是退出游戏。"""
    if event.type == pygame.QUIT:
        return False
    your_seat = getattr(controller, "seat", None)
    if event.type == pygame.KEYDOWN:
        if event.key == pygame.K_ESCAPE:
            # 样例弹窗直接收起；真实检定沿用对局里「Esc 放弃检定」的规则。
            controller.dispatch({"type": "ui", "action": "event_cancel"})
            return True
        intent = ui_input.handle_popup_key(
            pygame.key.name(event.key), popup, your_seat=your_seat
        )
        if intent is not None:
            controller.dispatch(intent)
        return True
    if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
        controller.dispatch(
            ui_input.handle_popup_click(
                event.pos, popup, layout=layout, your_seat=your_seat
            )
        )
    return True


def run_ui(controller, *, pump=None, frames=None, fps=FPS):
    """pygame 主循环：画快照 → 键鼠转意图 → 交给 controller。

    `pump` 返回一批 pygame 事件（默认 `pygame.event.get`），`frames` 限制帧数
    （默认一直跑到窗口关闭）；二者是可注入的测试端口，便于无显示器验证主循环。
    大厅未开局时先画大厅界面（准备 / 开始），开局后才画对局。
    """
    pygame = _load_pygame()
    pygame.display.init()
    pygame.font.init()
    pygame.display.set_caption(f"{config.GAME_NAME} v{config.VERSION}")
    clock = pygame.time.Clock()
    screen = canvas = layout = None
    frame = 0
    running = True

    try:
        while running and (frames is None or frame < frames):
            frame += 1
            controller.poll()
            view = controller.view
            chapter_map = controller.chapter_map
            lobby = _unstarted_lobby(controller)

            if lobby is not None:
                draft = _creation_draft(controller, lobby)
                if draft is not None:
                    layout = ui_render.make_create_layout(draft)
                    if screen is None or screen.get_size() != (
                        layout.width, layout.height
                    ):
                        screen, canvas = _open_window(pygame, layout)
                    for event in _next_events(pygame, pump):
                        if not _handle_create_event(
                            pygame, controller, draft, layout, event
                        ):
                            running = False
                            break
                    if not running:
                        break
                    # 事件可能改了职业（技能/法术行数变化）、点了返回或刚创建完，
                    # 用最新大厅/草稿重算，再决定这一帧画创建页还是等待房间。
                    lobby = _unstarted_lobby(controller)
                    if lobby is None:
                        continue
                    draft = _creation_draft(controller, lobby)
                    if draft is not None:
                        layout = ui_render.make_create_layout(draft)
                        if screen.get_size() != (layout.width, layout.height):
                            screen, canvas = _open_window(pygame, layout)
                        ui_render.render_create(
                            canvas, draft, layout=layout, notice=controller.notice
                        )
                        pygame.display.flip()
                        clock.tick(fps)
                        continue
                layout = ui_render.make_lobby_layout(
                    ui_render.lobby_capacity(lobby)
                )
                if screen is None or screen.get_size() != (
                    layout.width, layout.height
                ):
                    screen, canvas = _open_window(pygame, layout)
                for event in _next_events(pygame, pump):
                    if not _handle_lobby_event(
                        pygame, controller, lobby, layout, event
                    ):
                        running = False
                        break
                if not running:
                    break
                lobby = _unstarted_lobby(controller)
                if lobby is not None:
                    ui_render.render_lobby(
                        canvas,
                        lobby,
                        players=view.get("players") if view else None,
                        your_seat=getattr(controller, "seat", None),
                        notice=controller.notice,
                        room_code=_room_code(controller),
                    )
                    pygame.display.flip()
                    clock.tick(fps)
                    continue
                view = controller.view

            # 单机开局前先走角色创建页（联机在大厅分支里处理）：确认后带自建
            # 角色进图，「返回」/Esc 跳过创建、用默认角色进图。
            if getattr(controller, "creation_active", False):
                draft = controller.creation_draft
                layout = ui_render.make_create_layout(draft)
                if screen is None or screen.get_size() != (layout.width, layout.height):
                    screen, canvas = _open_window(pygame, layout)
                for event in _next_events(pygame, pump):
                    if not _handle_create_event(
                        pygame, controller, draft, layout, event
                    ):
                        running = False
                        break
                if not running:
                    break
                if getattr(controller, "creation_active", False):
                    draft = controller.creation_draft
                    layout = ui_render.make_create_layout(draft)
                    if screen.get_size() != (layout.width, layout.height):
                        screen, canvas = _open_window(pygame, layout)
                    ui_render.render_create(
                        canvas, draft, layout=layout, notice=controller.notice
                    )
                    pygame.display.flip()
                    clock.tick(fps)
                    continue
                view = controller.view

            if view is None:
                layout = layout if layout is not None else ui_render.make_layout(chapter_map)
                if screen is None:
                    screen, canvas = _open_window(pygame, layout)
                for event in _next_events(pygame, pump):
                    if event.type == pygame.QUIT or (
                        event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE
                    ):
                        running = False
                ui_render.render_notice(
                    canvas, controller.notice, title=config.GAME_NAME
                )
                pygame.display.flip()
                clock.tick(fps)
                continue

            layout = ui_render.layout_for_view(
                chapter_map, view,
                expanded=getattr(controller, "expanded_cards", set()),
            )
            if screen is None or screen.get_size() != (layout.width, layout.height):
                screen, canvas = _open_window(pygame, layout)

            # 结束页：事件层需要 over 按钮 rect → 提前算好挂 view（不等 render）
            if view.get("phase") == PHASE_OVER:
                rect_menu, rect_quit = ui_render.over_button_rects(layout)
                view["_over_menu_rect"] = rect_menu
                view["_over_quit_rect"] = rect_quit

            # 事件弹窗是叠在对局画面上的模态卡片：弹窗期间只接收它的点击/按键，
            # 但底层地图照常渲染（不清屏、不换窗口尺寸）。
            popup = getattr(controller, "popup", None)
            popup_layout = None
            if popup is not None:
                popup_layout = ui_render.make_popup_layout(
                    popup, width=layout.width, height=layout.height
                )
                for event in _next_events(pygame, pump):
                    if not _handle_popup_event(
                        pygame, controller, popup, popup_layout, event
                    ):
                        running = False
                        break
                if not running:
                    break
            else:
                for event in _next_events(pygame, pump):
                    if not _handle_event(
                        pygame, controller, chapter_map, layout, event
                    ):
                        running = False
                        break
                if not running:
                    break

                # 结束页按钮：to_menu → 重启主菜单循环；quit → 关窗
                over_action = getattr(controller, "_over_action", None)
                if over_action:
                    controller._over_action = None
                    pygame.quit()
                    return over_action  # "to_menu" 或 "quit"

            # 事件可能触发了敌人出场、换人或信息卡展开，用最新快照与展开状态
            # 重算布局，避免这一帧仍用旧布局画（展开的卡片会与下一张重叠）。
            view = controller.view
            layout = ui_render.layout_for_view(
                chapter_map, view,
                expanded=getattr(controller, "expanded_cards", set()),
            )
            if screen is None or screen.get_size() != (layout.width, layout.height):
                screen, canvas = _open_window(pygame, layout)
            ui_render.render(
                canvas,
                view,
                controller.chapter_map,
                layout=layout,
                your_seat=getattr(controller, "seat", None),
                expanded=getattr(controller, "expanded_cards", set()),
            )
            popup = getattr(controller, "popup", None)
            if popup is not None:
                popup_layout = ui_render.make_popup_layout(
                    popup, width=layout.width, height=layout.height
                )
                ui_render.render_popup(
                    canvas,
                    popup,
                    layout=popup_layout,
                    your_seat=getattr(controller, "seat", None),
                    notice=controller.notice,
                )
            elif controller.notice:
                canvas.text(
                    layout.map_x,
                    layout.height - 22,
                    controller.notice,
                    ui_render.active_theme().danger,
                    size=14,
                )
            pygame.display.flip()
            clock.tick(fps)
    finally:
        pygame.quit()


# 主菜单页按 Esc / 关窗的内部标记：与「暂无动作」（None）区分开。
_MENU_QUIT = object()


def run_menu(*, pump=None, frames=None, fps=FPS, error=None):
    """pygame 主菜单：三按钮 → MenuAction；关窗或主菜单页按 Esc 返回 None。

    `pump` / `frames` 与 `run_ui` 同义，是可注入的测试端口。菜单只负责收集
    开局参数，真正启动对局由 `launch_action` 接到既有入口。

    `error` 用于开局失败后重开菜单时把上一轮的错误显示在首页底部。
    """
    pygame = _load_pygame()
    pygame.display.init()
    pygame.font.init()
    pygame.display.set_caption(f"{config.GAME_NAME} v{config.VERSION}")
    clock = pygame.time.Clock()
    screen = pygame.display.set_mode((menu_module.WIDTH, menu_module.HEIGHT))
    canvas = ui_render.PygameCanvas(screen)
    menu = menu_module.MainMenu()
    if error:
        menu.error = error
    frame = 0
    text_input = {"editing": False}

    try:
        while frames is None or frame < frames:
            frame += 1
            for event in _next_events(pygame, pump):
                action = _handle_menu_event(pygame, menu, event)
                if action is _MENU_QUIT:
                    return None
                if action is not None:
                    return action
            _sync_menu_text_input(pygame, menu, text_input)
            menu.caret_on = (pygame.time.get_ticks() // 500) % 2 == 0
            menu_module.render(canvas, menu)
            pygame.display.flip()
            clock.tick(fps)
    finally:
        pygame.quit()
    return None


def _sync_menu_text_input(pygame, menu, state):
    """按名称编辑态开关文本输入，并把输入法候选窗对齐到名称行。

    `TEXTINPUT` 只在 `start_text_input()` 之后才发；非编辑态若一直开着，
    中文输入法会拦截端口与地址的按键。`state` 跨帧记录上次的开关状态，
    只在变化时调用，避免每帧重复设置。旧版 pygame 没有
    `set_text_input_rect`，用 getattr 降级（候选窗位置交给系统默认）。
    """
    editing = (
        menu.screen == menu_module.SCREEN_MENU and menu.name_editing
    ) or menu.screen == menu_module.SCREEN_JOIN
    if editing == state.get("editing"):
        return
    state["editing"] = editing
    if not editing:
        pygame.key.stop_text_input()
        return
    pygame.key.start_text_input()
    set_rect = getattr(pygame.key, "set_text_input_rect", None)
    if set_rect is not None:
        set_rect(pygame.Rect(*menu_module.name_rect()))


def _handle_menu_event(pygame, menu, event):
    """一条 pygame 事件 → MenuAction（开局）、_MENU_QUIT 或 None（继续）。"""
    if event.type == pygame.QUIT:
        return _MENU_QUIT
    if event.type == pygame.TEXTINPUT:
        # 玩家名称要支持中文：IME 组字结果只经 TEXTINPUT 的 event.text 给出；
        # 端口与地址仍走 KEYDOWN 的 ASCII 过滤（见 _menu_key_text）。
        return menu_module.handle_text(event.text, menu)
    if event.type == pygame.KEYDOWN:
        key = _menu_key_text(pygame, event)
        if key is None:
            return None
        if (
            key == "escape"
            and menu.screen == menu_module.SCREEN_MENU
            and not menu.name_editing
        ):
            # 名称编辑态按 Esc 只结束编辑，不退出进程。
            return _MENU_QUIT
        return menu_module.handle_key(key, menu)
    if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
        return menu_module.handle_click(event.pos, menu)
    return None


def _menu_key_text(pygame, event):
    """KEYDOWN → 菜单按键名 / 单字符；无法当作输入时返回 None。

    普通字符优先取 ``event.unicode``（带 Shift 信息，冒号能输进去），但中文
    输入法或小键盘常常给出空 ``unicode``，所以拿不到字符时按物理键位兜底
    （见 `_menu_key_fallback`）——否则「输入端口」这类纯数字输入会整段失灵。
    """
    if event.key == pygame.K_ESCAPE:
        return "escape"
    if event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
        return "enter"
    if event.key == pygame.K_BACKSPACE:
        return "backspace"
    if event.key == pygame.K_DELETE:
        return "delete"
    if event.key == pygame.K_LEFT:
        return "left"
    if event.key == pygame.K_RIGHT:
        return "right"
    if event.key == pygame.K_HOME:
        return "home"
    if event.key == pygame.K_END:
        return "end"
    char = getattr(event, "unicode", "")
    if len(char) == 1 and char.isprintable() and not char.isspace():
        # 中文输入法下 Shift+; 常被送成半角 ';'，地址里的冒号就输不进去：
        # 物理键位是分号且按着 Shift 时，直接当冒号处理。
        # 全角字符（全角冒号/数字）也一并交给 menu.normalize_input 归一化。
        if event.key == pygame.K_SEMICOLON and _shift_held(pygame):
            return ":"
        return char
    return _menu_key_fallback(pygame, event.key)


def _shift_held(pygame):
    """Shift 是否按下（取不到时按未按下处理，不能因此丢输入）。"""
    try:
        return bool(pygame.key.get_mods() & pygame.KMOD_SHIFT)
    except Exception:
        return False


def _menu_key_fallback(pygame, key):
    """``unicode`` 为空时的按键兜底：数字（含小键盘）、字母与地址需要的标点。"""
    for prefix in ("K_KP", "K_"):
        for digit in range(10):
            if key == getattr(pygame, f"{prefix}{digit}", None):
                return str(digit)
    shift = _shift_held(pygame)
    for name in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        if key == getattr(pygame, f"K_{name.lower()}", None):
            return name if shift else name.lower()
    for name, char in (
        ("K_PERIOD", "."),
        ("K_KP_PERIOD", "."),
        ("K_MINUS", "-"),
        ("K_KP_MINUS", "-"),
        ("K_COLON", ":"),
        ("K_SEMICOLON", ":"),
        ("K_SLASH", "/"),
        ("K_KP_DIVIDE", "/"),
    ):
        if key == getattr(pygame, name, None):
            return char
    return None


def launch_action(action, chapter=DEFAULT_CHAPTER, *, error_sink=None):
    """把主菜单决定接到既有开局流程，与命令行共用同一套入口。

    图形模式已有大厅界面：进房后先画大厅（准备 / 开始），全员准备后 Host
    点开始时由服务器广播「对局开始」，然后进入对局界面。

    `error_sink` 是可选列表：开房 / 连接失败时把错误文本写进去，供入口重开
    菜单时显示，而不是让进程直接退出。

    返回值：0 正常结束 / 1 联机失败 / "to_menu" 请求重启菜单循环。
    """
    if action.kind == menu_module.ACTION_SINGLE:
        chapter_map = board.load_map(chapter)
        session = build_local_session(chapter, action.players, chapter_map=chapter_map)
        result = run_ui(LocalController(session, chapter_map, create_character=True))
        # run_ui 返回 None=正常关窗 或 "to_menu"=请求回主菜单；其他（测试 mock）→ 0
        if result is None or result == 0 or result is False:
            return 0
        if result == "to_menu":
            return "to_menu"
        return 0
    if action.kind == menu_module.ACTION_HOST:
        joined = host_game(
            action.port,
            chapter=chapter,
            player_count=action.players,
            console=False,
            error_sink=error_sink,
            load_save=action.load_save,
            name=action.name,
        )
        return 0 if joined else 1
    if action.kind == menu_module.ACTION_JOIN:
        joined = run_online_ui(
            (action.host, action.port),
            board.load_map(chapter),
            error_sink=error_sink,
            name=action.name,
        )
        return 0 if joined else 1
    raise ValueError(f"未知开局方式：{action.kind}")


def run_online_ui(
    address,
    chapter_map,
    *,
    pump=None,
    frames=None,
    client_factory=Client,
    claim_token=None,
    name=None,
    error_sink=None,
):
    """联机图形界面：连 Host、收发意图与广播；返回是否成功加入过房间。

    连接失败时除了 print，还把错误写进 `error_sink`（若给出），让主菜单能把
    失败原因显示出来而不是直接退进程。`name` 是主菜单输入的玩家名称。
    """
    controller = RemoteController(chapter_map)
    target = f"{address[0]}:{address[1]}"
    try:
        controller.connect(
            address,
            client_factory=client_factory,
            claim_token=claim_token,
            name=name,
        )
    except KeyboardInterrupt:
        # 建连期间按了 Ctrl+C：当成「取消连接」回到菜单，而不是把进程打断
        # 在这里留下一屏 socket 堆栈（曾经的表现就是「输入端口后自动崩溃」）。
        message = f"已取消连接：{target}"
        print(message)
        if error_sink is not None:
            error_sink.append(message)
        return False
    except OSError as exc:
        message = f"连接 Host 失败：{target}（{exc}）"
        print(message)
        if error_sink is not None:
            error_sink.append(message)
        return False
    try:
        run_ui(controller, pump=pump, frames=frames)
    finally:
        controller.close()
    return True


def host_game(
    port=DEFAULT_PORT,
    *,
    chapter=DEFAULT_CHAPTER,
    player_count=2,
    read=None,
    write=None,
    console=True,
    error_sink=None,
    load_save=False,
    save_manager=None,
    name="",
):
    """开房：本机运行权威服务器，再以客户端身份加入自己的房间。

    ``load_save``：读档房——开局时按玩家名称从存档恢复角色（#72）；
    ``save_manager`` 可注入，默认用 ``SaveManager()`` 读写 ``data/saves``；
    ``name`` 是主菜单输入的玩家名称，随 Host 自己的握手发出（留空不发送）。
    """
    chapter_map = board.load_map(chapter)
    session = build_local_session(chapter, player_count, chapter_map=chapter_map)
    if load_save and save_manager is None:
        save_manager = SaveManager()
    try:
        server = Server(
            session,
            host=HOST_BIND,
            port=port,
            require_start=True,
            reserve_host=True,
            load_save=load_save,
            save_manager=save_manager,
        ).start()
    except OSError as exc:
        message = f"无法在端口 {port} 开房：{exc}"
        (write or print)(message)
        if error_sink is not None:
            error_sink.append(message)
        return False
    try:
        (write or print)(f"房间已开启，端口 {server.port}")
        (write or print)(
            f"其他玩家用 --join <本机 IP>:{server.port} 加入"
        )
        address = (LOCAL_HOST, server.port)
        if console:
            return run_online(
                address,
                read=read or _console_read,
                write=write or print,
                claim_token=server.host_token,
                name=name,
            )
        # 自连失败时同样要能看到原因，而不是无提示地重开菜单。
        return run_online_ui(
            address,
            chapter_map,
            claim_token=server.host_token,
            name=name,
            error_sink=error_sink,
        )
    finally:
        server.stop()


def _console_read():
    """读一行控制台输入；输入流结束（EOF）返回 None 表示退出。"""
    try:
        return input("> ")
    except EOFError:
        return None


def main(argv=None) -> int:
    """游戏入口：无参数进主菜单；`--single` 本地对局，`--host` 开房，`--join` 加入。"""
    parser = argparse.ArgumentParser(
        prog="game.main",
        description=f"{config.GAME_NAME}：本地单机或局域网联机对局",
    )
    parser.add_argument(
        "--single", action="store_true", help="本地单机对局（无需网络）"
    )
    parser.add_argument(
        "--host", action="store_true", help="开房：本机作为 Host 并加入对局"
    )
    parser.add_argument(
        "--join", metavar="<ip[:port]>", help="加入 Host，例如 192.168.1.5:8765"
    )
    parser.add_argument(
        "--port", type=int, default=DEFAULT_PORT, help=f"开房端口（默认 {DEFAULT_PORT}）"
    )
    parser.add_argument(
        "--chapter", default=DEFAULT_CHAPTER, help="章节 ID（默认 chapter1）"
    )
    parser.add_argument(
        "--players",
        type=int,
        default=2,
        choices=range(1, len(ROLE_ORDER) + 1),
        help="开局角色数量（1–4，默认 2）",
    )
    parser.add_argument(
        "--console",
        action="store_true",
        help="用控制台文本模式（无图形环境）",
    )
    args = parser.parse_args(argv)

    modes = [args.single, args.host, bool(args.join)]
    if sum(modes) > 1:
        print("只能选择 --single / --host / --join 之一")
        parser.print_help()
        return 1
    if sum(modes) == 0 and args.console:
        # 控制台模式没有主菜单可画：要求显式给出开局方式。
        parser.print_help()
        return 1

    address = None
    if args.join:
        try:
            address = parse_address(args.join, args.port)
        except ValueError:
            print(f"无法解析加入地址：{args.join}（示例：192.168.1.5:8765）")
            return 1

    try:
        if sum(modes) == 0:
            # 菜单循环：开局失败（端口被占、连不上 Host）回到菜单显示错误；
            # 对局结束（to_menu）也回到菜单继续选，而不是让窗口随进程一起消失。
            errors = []
            while True:
                action = run_menu(error=errors[-1] if errors else None)
                if action is None:
                    return 0
                errors.clear()
                try:
                    code = launch_action(action, args.chapter, error_sink=errors)
                except ValueError as exc:
                    # 只接开局准备阶段的 ValueError（BoardError / MenuError）。
                    # SessionError / LobbyError / ClientError 都是 RuntimeError，
                    # 与 pygame.error 一样走外层退出逻辑，不被误标成启动失败。
                    errors.append(f"无法启动对局：{exc}")
                    code = 1
                if code == "to_menu":
                    continue
                if code == 0:
                    return 0
                # code == 1（联机失败）：errors 已被 error_sink 或 ValueError 填上，
                # 下一轮菜单 run_menu(error=errors[-1]) 会显示。

        if args.single:
            chapter_map = board.load_map(args.chapter)
            session = build_local_session(
                args.chapter, args.players, chapter_map=chapter_map
            )
            if args.console:
                run_single(session, read=_console_read, write=print)
            else:
                run_ui(LocalController(session, chapter_map, create_character=True))
            return 0

        if args.host:
            joined = host_game(
                args.port,
                chapter=args.chapter,
                player_count=args.players,
                read=_console_read if args.console else None,
                write=print if args.console else None,
                console=args.console,
            )
            return 0 if joined else 1

        if args.console:
            joined = run_online(address, read=_console_read, write=print)
        else:
            joined = run_online_ui(address, board.load_map(args.chapter))
        return 0 if joined else 1
    except ValueError as exc:
        print(f"无法启动对局：{exc}")
        return 1
    except RuntimeError as exc:
        print(f"无法启动对局：{exc}")
        return 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        # Ctrl+C 正常退出：不打印 socket/栈堆（建连阻塞时最容易误按）。
        print("\n已退出")
        sys.exit(0)
