"""pygame 渲染：地图、角色、敌人与 UI 绘制。

渲染入口只依赖状态机广播快照与地图数据，不读状态机；通过最小画布接口
（clear / rect / text）绘制，测试用记录画布即可，只有使用 ``PygameCanvas``
时才会 import pygame。
"""

from __future__ import annotations

from dataclasses import dataclass

from game import config
from game import session as session_module
from game import board as board_module
from game.combat import in_range_and_sight
from game.lobby import HOST_SEAT

BACKGROUND = (245, 240, 225)
TILE_COLORS = {
    config.TERRAIN_PASSABLE: (232, 226, 205),
    config.TERRAIN_BLOCKED: (70, 70, 70),
    config.TERRAIN_DIFFICULT: (196, 168, 120),
}
TILE_OUTLINE = (150, 140, 120)
TEXT_COLOR = (30, 30, 30)
MUTED = (110, 110, 110)
ACCENT = (17, 85, 204)
DANGER = (170, 40, 40)
PLAYER_COLOR = (30, 110, 210)
BUTTON_COLOR = (200, 200, 190)
PANEL_BG = (255, 255, 250)
ENEMY_COLOR = (180, 60, 50)
ENEMY_RANGED_COLOR = (130, 70, 160)
ENEMY_DOWN_COLOR = (150, 150, 150)
RANGE_HIGHLIGHT = (255, 215, 90)
MY_SEAT_COLOR = (255, 236, 170)
OTHER_SEAT_COLOR = (238, 238, 238)
EXIT_BADGE_COLOR = (24, 128, 72)
MARKER_SYMBOLS = {
    board_module.MARKER_SPAWN: "S",
    board_module.MARKER_EXIT: "E",
}

# ---- 角色素材（PR #44 已合入 assets/）----
import os as _os
_ASSETS_ROOT = _os.path.normpath(
    _os.path.join(_os.path.dirname(__file__), "..", "..", "..", "assets")
)
ROLE_ASSET_FILES = {
    "战士": "char_warrior.png",
    "游侠": "char_ranger.png",
    "法师": "char_mage.png",
    "医师": "char_medic.png",
}


def role_asset_path(role):
    """角色职业名 → PNG 文件绝对路径；找不到返回 None。"""
    filename = ROLE_ASSET_FILES.get(role)
    if filename is None:
        return None
    path = _os.path.join(_ASSETS_ROOT, filename)
    return path if _os.path.isfile(path) else None

# 面板里固定预留的名额；实际渲染/点击按「至少这么多、按快照数量放大」计算。
ENEMY_SLOTS = 4
PLAYER_SLOTS = 4
ENEMY_ROW_HEIGHT = 26
PLAYER_ROW_HEIGHT = 38
LOG_LINES = 6
LOG_LINE_HEIGHT = 20
BUTTON_HEIGHT = 32
HEADER_HEIGHT = 44
PLAYER_LABEL_GAP = 24


@dataclass(frozen=True)
class Layout:
    """窗口布局：地图、面板、敌人行、玩家行、按钮与日志的位置。"""

    tile_size: int
    map_x: int
    map_y: int
    map_width: int
    map_height: int
    panel_x: int
    panel_width: int
    width: int
    height: int
    enemy_rows_y: int
    enemy_row_height: int
    player_rows_y: int
    player_row_height: int
    end_turn_rect: tuple[int, int, int, int]
    log_y: int


def make_layout(
    chapter_map,
    *,
    tile_size=48,
    margin=16,
    panel_width=300,
    enemy_rows=ENEMY_SLOTS,
    player_rows=PLAYER_SLOTS,
) -> Layout:
    """按地图尺寸与面板行数计算布局；渲染与输入共用同一份布局。

    面板行数默认按预留名额算；拿快照渲染/输入时应改用 ``layout_for_view``，
    它会按实际敌人/玩家数量放大，避免超出预留名额的行重叠。
    """
    # 顶部预留状态行（阶段 / 当前玩家 / 移动力），地图从它下面开始。
    map_x = margin
    map_y = margin + HEADER_HEIGHT
    map_width = chapter_map.width * tile_size
    map_height = chapter_map.height * tile_size
    panel_x = map_x + map_width + margin

    enemy_rows_y = margin + HEADER_HEIGHT
    player_rows_y = (
        enemy_rows_y + enemy_rows * ENEMY_ROW_HEIGHT + PLAYER_LABEL_GAP
    )
    button_y = player_rows_y + player_rows * PLAYER_ROW_HEIGHT + 12
    log_y = button_y + BUTTON_HEIGHT + 40   # 留一行显示技能/法术快捷提示

    height = max(
        map_y + map_height + margin,
        log_y + LOG_LINES * LOG_LINE_HEIGHT + 32 + margin,
    )
    return Layout(
        tile_size=tile_size,
        map_x=map_x,
        map_y=map_y,
        map_width=map_width,
        map_height=map_height,
        panel_x=panel_x,
        panel_width=panel_width,
        width=panel_x + panel_width + margin,
        height=height,
        enemy_rows_y=enemy_rows_y,
        enemy_row_height=ENEMY_ROW_HEIGHT,
        player_rows_y=player_rows_y,
        player_row_height=PLAYER_ROW_HEIGHT,
        end_turn_rect=(panel_x, button_y, panel_width, BUTTON_HEIGHT),
        log_y=log_y,
    )


def layout_for_view(chapter_map, view, **kwargs) -> Layout:
    """按快照里实际敌人/玩家数量放大面板预留行数，避免第 5 行起重叠。"""
    return make_layout(
        chapter_map,
        enemy_rows=max(ENEMY_SLOTS, len(view.get("enemies", []))),
        player_rows=max(PLAYER_SLOTS, len(view.get("players", []))),
        **kwargs,
    )


def player_by_seat(view, seat):
    for player in view.get("players", []):
        if player.get("seat") == seat:
            return player
    return None


def current_player(view):
    return player_by_seat(view, view.get("current_seat"))


def enemy_row_rect(index: int, layout: Layout) -> tuple[int, int, int, int]:
    """敌人面板第 index 行的矩形，输入层点击命中用。"""
    return (
        layout.panel_x,
        layout.enemy_rows_y + index * layout.enemy_row_height,
        layout.panel_width,
        layout.enemy_row_height,
    )


def player_row_rect(index: int, layout: Layout) -> tuple[int, int, int, int]:
    """队伍面板第 index 行的矩形，渲染与输入共用。"""
    return (
        layout.panel_x,
        layout.player_rows_y + index * layout.player_row_height,
        layout.panel_width,
        layout.player_row_height,
    )


def _tile_rect(x: int, y: int, layout: Layout):
    return (
        layout.map_x + x * layout.tile_size,
        layout.map_y + y * layout.tile_size,
        layout.tile_size,
        layout.tile_size,
    )


def enemy_color(enemy):
    """敌人颜色：近战/远程可区分，倒地用灰色。"""
    if enemy.get("down"):
        return ENEMY_DOWN_COLOR
    if int(enemy.get("range", 1) or 1) > 1:
        return ENEMY_RANGED_COLOR
    return ENEMY_COLOR


def player_attack_range(player):
    """玩家快照里的射程；缺字段时按近战 1 处理。"""
    return int(player.get("range", 1) or 1)


def player_tile(player):
    """玩家在地图上的占格；已撤离（evacuated）或缺坐标时返回 None。"""
    if player.get("evacuated"):
        return None
    pos = player.get("pos", [0, 0])
    if pos is None:
        return None
    return (pos[0], pos[1])


def exit_tiles(chapter_map):
    """撤离点格集合：地图数据（exit_points）与格子标记（MARKER_EXIT）的并集。"""
    return set(chapter_map.exit_points) | {
        position
        for position, cell in chapter_map.cells.items()
        if board_module.MARKER_EXIT in cell.markers
    }


def can_reach_tile(player, chapter_map, point):
    """该玩家能否攻击到 point：射程 + （远程）视线，复用 combat 的判定。"""
    position = player_tile(player)
    if position is None:
        return False
    return in_range_and_sight(
        position, point, player_attack_range(player), chapter_map.cells
    )


def attack_tiles(view, chapter_map):
    """战斗阶段当前玩家的攻击范围：射程内且（远程）有视线。"""
    if view.get("phase") != session_module.PHASE_COMBAT:
        return set()
    player = current_player(view)
    if player is None:
        return set()
    return {
        point
        for point in chapter_map.cells
        if can_reach_tile(player, chapter_map, point)
    }


def player_abilities(player) -> list:
    """该角色可用的 (action, entry) 列表，序号与面板提示一致（技能在前、法术在后）。"""
    role = player.get("role") if player else None
    result = []
    for action in ("skill", "spell"):
        for entry in config.ABILITY_ACTIONS[action]["load"]():
            if role in entry["roles"]:
                result.append((action, entry))
    return result


def ability_hint(view) -> str:
    """当前玩家可用的技能/法术快捷提示（数字键施放）。"""
    player = current_player(view)
    if player is None or player.get("evacuated"):
        return ""
    parts = [
        f"{index + 1} {entry['name']}"
        for index, (_action, entry) in enumerate(player_abilities(player))
    ]
    return ("技能：" + "  ".join(parts)) if parts else ""


def _draw_map(canvas, chapter_map, view, layout: Layout):
    players_by_pos = {}
    for player in view.get("players", []):
        position = player_tile(player)
        if position is not None:
            players_by_pos.setdefault(position, []).append(player)
    enemies_by_pos = {}
    for enemy in view.get("enemies", []):
        pos = enemy.get("pos")
        if pos is not None:
            enemies_by_pos.setdefault((pos[0], pos[1]), []).append(enemy)
    highlight = attack_tiles(view, chapter_map)
    exits = exit_tiles(chapter_map)

    for (x, y), cell in chapter_map.cells.items():
        rx, ry, rw, rh = _tile_rect(x, y, layout)
        fill = TILE_COLORS.get(cell.terrain, TILE_COLORS[config.TERRAIN_PASSABLE])
        canvas.rect(rx, ry, rw, rh, fill, TILE_OUTLINE)
        if (x, y) in highlight:
            canvas.rect(rx, ry, rw, rh, RANGE_HIGHLIGHT, None)
        if cell.event_id:
            canvas.text(rx + 13, ry + 11, "?", ACCENT, size=20)
        for row, marker in enumerate(cell.markers):
            if marker == board_module.MARKER_EXIT:
                # 撤离点用绿色 E 角标单独绘制（画在玩家之上，避免被站上去的玩家盖住）。
                continue
            canvas.text(
                rx + 4,
                ry + rh - 18 - row * 14,
                MARKER_SYMBOLS.get(marker, marker),
                MUTED,
                size=12,
            )
        players = players_by_pos.get((x, y), [])
        for index, player in enumerate(players):
            # 同格多人时错开叠放，保证每个人都与站位可见。
            offset = index * 5
            px = rx + offset
            py = ry + offset
            pw = rw - offset
            ph = rh - offset
            asset = role_asset_path(player.get("role"))
            tile = layout.tile_size
            if asset and hasattr(canvas, "image") and canvas.image(px, py, asset, size=tile - offset * 2):
                # 贴图成功：倒地叠红叉
                if player.get("downed"):
                    canvas.text(px + (tile - offset * 2) // 2 - 6, py + (tile - offset * 2) // 2 - 10,
                                "X", (200, 40, 40), size=28)
            else:
                # fallback：蓝方块
                canvas.rect(px + 6, py + 6, pw - 12, ph - 12, PLAYER_COLOR, None)
                canvas.text(px + 9, py + 6, player.get("name", "?"), (255, 255, 255), size=12)
        enemies = enemies_by_pos.get((x, y), [])
        for index, enemy in enumerate(enemies):
            offset = index * 4
            canvas.rect(
                rx + 4 + offset,
                ry + 4 + offset,
                rw - 8 - offset,
                rh - 8 - offset,
                enemy_color(enemy),
                None,
            )
            canvas.text(
                rx + 7 + offset,
                ry + 6 + offset,
                enemy.get("name", "?"),
                (255, 255, 255),
                size=12,
            )
        if (x, y) in exits:
            # 撤离点角标最后画：即使玩家站在撤离点格上也清晰可见。
            badge_x, badge_y = rx + rw - 24, ry + 4
            canvas.rect(badge_x, badge_y, 20, 20, EXIT_BADGE_COLOR, None)
            canvas.text(
                badge_x + 5, badge_y + 2,
                MARKER_SYMBOLS[board_module.MARKER_EXIT],
                (255, 255, 255), size=14,
            )


def _draw_status(canvas, view, layout: Layout, your_seat=None):
    phase = view.get("phase", "")
    current = current_player(view)
    canvas.text(
        layout.map_x,
        layout.map_y - HEADER_HEIGHT,
        f"阶段：{phase}",
        TEXT_COLOR,
        size=20,
    )
    if current is not None:
        line = (
            f"当前玩家：{current.get('name', '')}（seat {current.get('seat')}） "
            f"移动力 {current.get('move_points', 0)}"
        )
    else:
        line = "当前玩家：—"
    if your_seat is not None:
        line += f" ｜ 你的座位：seat {your_seat}"
    canvas.text(
        layout.map_x,
        layout.map_y - 22,
        line,
        TEXT_COLOR,
        size=16,
    )


def _draw_panel(canvas, view, layout: Layout, your_seat=None):
    canvas.rect(layout.panel_x, 0, layout.panel_width + 8, layout.height, PANEL_BG, None)
    canvas.text(layout.panel_x, 16, "战斗面板", TEXT_COLOR, size=20)

    for enemy in view.get("enemies", []):
        index = enemy.get("index", 0)
        row_x, row_y, row_w, row_h = enemy_row_rect(index, layout)
        fill = (250, 235, 225) if not enemy.get("down") else (235, 235, 235)
        canvas.rect(row_x, row_y, row_w, row_h, fill, TILE_OUTLINE)
        if enemy.get("down"):
            state = "倒地"
        else:
            state = f"HP {enemy.get('hp', 0)}/{enemy.get('max_hp', 0)}"
        boss = "（Boss）" if enemy.get("boss") else ""
        canvas.text(
            row_x + 6,
            row_y + 4,
            f"[{index}] {enemy.get('name', '')}{boss} {state}",
            TEXT_COLOR,
            size=14,
        )

    canvas.text(
        layout.panel_x,
        layout.player_rows_y - 20,
        "队伍（点击治疗 / 复活）",
        TEXT_COLOR,
        size=16,
    )
    for index, player in enumerate(view.get("players", [])):
        row_x, row_y, row_w, row_h = player_row_rect(index, layout)
        current = player.get("seat") == view.get("current_seat")
        mine = your_seat is not None and player.get("seat") == your_seat
        if mine:
            fill = MY_SEAT_COLOR
        elif current:
            fill = (225, 235, 250)
        else:
            fill = OTHER_SEAT_COLOR
        canvas.rect(row_x, row_y, row_w, row_h, fill, TILE_OUTLINE)
        if player.get("evacuated"):
            state = "已撤离"
        elif player.get("downed"):
            state = "倒地"
        else:
            state = f"HP {player.get('hp', 0)}/{player.get('max_hp', 0)}"
        prefix = "★ " if mine else ""
        canvas.text(
            layout.panel_x + 6,
            row_y + 3,
            f"{prefix}seat {player.get('seat')} {player.get('name', '')} {state}"
            f" 移动力 {player.get('move_points', 0)}",
            TEXT_COLOR,
            size=13,
        )
        if not player.get("evacuated"):
            # v1.4：体力/魔力是技能与法术的资源，必须可见才有意义。
            canvas.text(
                layout.panel_x + 16,
                row_y + 19,
                f"体力 {player.get('stamina', 0)}/{player.get('max_stamina', 0)}"
                f"   魔力 {player.get('mana', 0)}/{player.get('max_mana', 0)}",
                MUTED,
                size=12,
            )

    bx, by, bw, bh = layout.end_turn_rect
    canvas.rect(bx, by, bw, bh, BUTTON_COLOR, TILE_OUTLINE)
    canvas.text(bx + 80, by + 8, "结束回合（Enter）", TEXT_COLOR, size=14)

    hint = ability_hint(view)
    if hint:
        canvas.text(layout.panel_x, by + bh + 10, hint, MUTED, size=12)

    for offset, entry in enumerate(view.get("log", [])[-LOG_LINES:]):
        canvas.text(
            layout.panel_x,
            layout.log_y + offset * LOG_LINE_HEIGHT,
            str(entry),
            MUTED,
            size=13,
        )

    if view.get("phase") == session_module.PHASE_OVER:
        outcome = view.get("outcome", "对局结束")
        # 深灰遮罩（盖住对局画面）
        canvas.rect(0, 0, layout.width, layout.height, (40, 40, 40), None)
        # 居中大号标题
        canvas.text(layout.width // 2 - 120, layout.height // 2 - 96,
                    f"对局结束：{outcome}", (255, 220, 120), size=36)
        detail = end_detail(view)
        if detail:
            canvas.text(layout.width // 2 - 120, layout.height // 2 - 52,
                        detail, MUTED, size=16)
        # 两个按钮（用 over_button_rects 统一计算）
        rect_menu, rect_quit = over_button_rects(layout)
        canvas.rect(*rect_menu, BUTTON_COLOR, TILE_OUTLINE)
        canvas.text(rect_menu[0] + 28, rect_menu[1] + 8, "返回主菜单", TEXT_COLOR, size=14)
        canvas.rect(*rect_quit, BUTTON_COLOR, TILE_OUTLINE)
        canvas.text(rect_quit[0] + 56, rect_quit[1] + 8, "退出", TEXT_COLOR, size=14)


def end_detail(view):
    """结束页副标题：胜利区分「通关」与「即将进入下一章」；失败时为空。

    next_chapter 有值表示多图版本会进入下一章；本版只识别字段、不载入地图。
    """
    if view.get("outcome") != session_module.OUTCOME_WIN:
        return ""
    next_chapter = view.get("next_chapter")
    if next_chapter:
        return f"即将进入下一章：{next_chapter}"
    return "通关"


def over_button_rects(layout):
    """结束页两个按钮的 rect（事件层在 render 前需要用）。"""
    btn_w, btn_h = 180, BUTTON_HEIGHT
    cx = layout.width // 2 - btn_w // 2
    rect_menu = (cx, layout.height // 2 - 10, btn_w, btn_h)
    rect_quit = (cx, layout.height // 2 + 30, btn_w, btn_h)
    return rect_menu, rect_quit


def render(canvas, view, chapter_map, *, layout=None, your_seat=None) -> Layout:
    """把快照画到画布上；返回实际使用的布局（输入层可复用）。"""
    if layout is None:
        layout = layout_for_view(chapter_map, view)
    canvas.clear(BACKGROUND)
    _draw_status(canvas, view, layout, your_seat=your_seat)
    _draw_map(canvas, chapter_map, view, layout)
    _draw_panel(canvas, view, layout, your_seat=your_seat)
    return layout


# ---- 大厅渲染 / 交互 ----


@dataclass(frozen=True)
class LobbyLayout:
    """大厅界面布局：每个 seat 的行、准备按钮与开始按钮的位置。"""

    width: int
    height: int
    row_y: int
    row_height: int
    prepare_rect: tuple[int, int, int, int]
    start_rect: tuple[int, int, int, int]


def make_lobby_layout(capacity=4) -> LobbyLayout:
    width = 560
    margin = 30
    row_y = 90
    row_height = 40
    prepare_y = row_y + capacity * row_height + 24
    # 按钮下方另留一行给提示文字（notice），避免与按钮垂直重叠。
    return LobbyLayout(
        width=width,
        height=prepare_y + 44 + 12 + 28,
        row_y=row_y,
        row_height=row_height,
        prepare_rect=(margin, prepare_y, 200, 44),
        start_rect=(margin + 220, prepare_y, 160, 44),
    )


def lobby_capacity(lobby):
    """大厅快照的座位容量：优先用 ``capacity``，缺字段时按 seats 数量。"""
    return int(lobby.get("capacity") or len(lobby.get("seats", [])) or 4)


def lobby_seat(lobby, seat):
    """大厅快照里 seat 号对应的条目；没有返回 None。"""
    for entry in lobby.get("seats", []):
        if entry.get("seat") == seat:
            return entry
    return None


def lobby_row_rect(index: int, layout: LobbyLayout) -> tuple[int, int, int, int]:
    return (30, layout.row_y + index * layout.row_height, layout.width - 60, layout.row_height)


def lobby_seat_text(seat, player=None, your_seat=None):
    """单个 seat 的一行说明：名字、准备状态与占用情况。"""
    number = seat.get("seat")
    name = player.get("name", "") if player else ""
    mark = "我的" if your_seat is not None and number == your_seat else ""
    if not seat.get("occupied"):
        state = "空缺"
    elif seat.get("ready"):
        state = "已准备"
    else:
        state = "未准备"
    parts = [f"seat {number}"]
    if name:
        parts.append(name)
    parts.append(state)
    if mark:
        parts.append(f"（{mark}）")
    return " ".join(parts)


def render_lobby(canvas, lobby, *, players=None, your_seat=None, notice=None) -> LobbyLayout:
    """渲染大厅：每个 seat 的名字与准备/未准备状态、准备与开始按钮、提示行。"""
    layout = make_lobby_layout(lobby_capacity(lobby))
    canvas.clear(BACKGROUND)
    canvas.text(30, 24, "房间准备", TEXT_COLOR, size=24)
    by_seat = {
        player.get("seat"): player for player in (players or [])
    }
    for index, seat in enumerate(lobby.get("seats", [])):
        x, y, w, h = lobby_row_rect(index, layout)
        mine = your_seat is not None and seat.get("seat") == your_seat
        canvas.rect(
            x, y, w, h,
            MY_SEAT_COLOR if mine else OTHER_SEAT_COLOR,
            TILE_OUTLINE,
        )
        canvas.text(
            x + 10,
            y + 10,
            lobby_seat_text(seat, by_seat.get(seat.get("seat")), your_seat),
            TEXT_COLOR,
            size=16,
        )

    if your_seat is not None and your_seat != HOST_SEAT:
        prepare_rect = layout.prepare_rect
        canvas.rect(
            prepare_rect[0], prepare_rect[1], prepare_rect[2], prepare_rect[3],
            BUTTON_COLOR, TILE_OUTLINE,
        )
        canvas.text(
            prepare_rect[0] + 70, prepare_rect[1] + 10,
            "准备 / 取消", TEXT_COLOR, size=16,
        )
    if your_seat == HOST_SEAT:
        start_rect = layout.start_rect
        fill = ACCENT if lobby.get("can_start") else MUTED
        canvas.rect(start_rect[0], start_rect[1], start_rect[2], start_rect[3], fill, TILE_OUTLINE)
        canvas.text(start_rect[0] + 40, start_rect[1] + 10, "开始", (255, 255, 255), size=16)
    if notice:
        canvas.text(
            30, layout.prepare_rect[1] + layout.prepare_rect[3] + 12,
            notice, DANGER, size=14,
        )
    return layout


def render_notice(canvas, text, *, layout=None, title=None):
    """在画布上画错误 / 断线提示（联机入口用）。

    给了 layout 时从地图原点（窗口内容区左上）开始画，否则用默认边距。
    """
    canvas.clear(BACKGROUND)
    x, y = (layout.map_x, layout.map_y) if layout is not None else (24, 24)
    if title:
        canvas.text(x, y, title, TEXT_COLOR, size=22)
        y += 36
    canvas.text(x, y, text, DANGER, size=16)


# 中文字形回退顺序：Windows 常见字体在前，再补 Linux / macOS 常见 CJK 字体。
FONT_CANDIDATES = (
    "Microsoft YaHei",
    "SimHei",
    "SimSun",
    "Noto Sans CJK SC",
    "WenQuanYi Zen Hei",
    "PingFang SC",
    "Arial Unicode MS",
)


# 直接硬编码字体文件路径 —— pygame.font.match_font 在 Win32 上枚举注册表会崩。
_FONT_FILES_WINDOWS = (
    r"C:\Windows\Fonts\msyh.ttc",       # 微软雅黑（Regular）
    r"C:\Windows\Fonts\msyhbd.ttc",     # 微软雅黑 Bold
    r"C:\Windows\Fonts\simhei.ttf",    # 黑体
    r"C:\Windows\Fonts\simsun.ttc",     # 宋体
    r"C:\Windows\Fonts\simfang.ttf",    # 仿宋
    r"C:\Windows\Fonts\simkai.ttf",     # 楷体
    r"C:\Windows\Fonts\STKAITI.TTF",    # 华文楷体
    r"C:\Windows\Fonts\STFANGSO.TTF",   # 华文仿宋
)
_FONT_FILES_OTHER = (
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",   # Linux
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/System/Library/Fonts/PingFang.ttc",                       # macOS
)


def load_font(pygame, size):
    """先试 match_font（测试可 mock），崩了或返回 None 再走硬编码路径（Win32 fallback）。"""
    import os
    # 第一优先：match_font（被测试 mock 控制；真实 Win32 可能崩，捕获后继续）
    for name in FONT_CANDIDATES:
        try:
            path = pygame.font.match_font(name)
        except Exception:
            path = None
        if path:
            return pygame.font.Font(path, size)
    # 第二优先：硬编码字体文件路径（Win32 上 match_font 枚举注册表崩，这里兜底）
    candidates = _FONT_FILES_WINDOWS if os.name == "nt" else _FONT_FILES_OTHER
    for path in candidates:
        if os.path.isfile(path):
            try:
                return pygame.font.Font(path, size)
            except Exception:
                continue
    return pygame.font.Font(None, size)


class PygameCanvas:
    """最小画布接口的 pygame 适配器；构造时才 import pygame。"""

    def __init__(self, screen):
        import pygame

        self._pygame = pygame
        self.screen = screen
        self._fonts: dict[int, object] = {}

    def _get_font(self, size):
        if size not in self._fonts:
            self._fonts[size] = load_font(self._pygame, size)
        return self._fonts[size]

    def clear(self, color):
        self.screen.fill(color)

    def rect(self, x, y, w, h, fill=None, outline=None):
        pygame = self._pygame
        if fill is not None:
            pygame.draw.rect(self.screen, fill, (x, y, w, h))
        if outline is not None:
            pygame.draw.rect(self.screen, outline, (x, y, w, h), 1)

    def text(self, x, y, text, color, *, size=16):
        font = self._get_font(size)
        surface = font.render(str(text), True, color)
        self.screen.blit(surface, (x, y))

    def image(self, x, y, path, *, size=48):
        """加载图片并 blit 到 (x,y)，缩到 size×size。找不到文件返回 False（调用方 fallback）。"""
        import os
        pygame = self._pygame
        if not hasattr(self, "_images"):
            self._images = {}
        cache_key = (path, size)
        if cache_key not in self._images:
            if not path or not os.path.isfile(path):
                self._images[cache_key] = None
            else:
                try:
                    sur = pygame.image.load(path).convert_alpha()
                    self._images[cache_key] = pygame.transform.scale(sur, (size, size))
                except Exception:
                    self._images[cache_key] = None
        sur = self._images[cache_key]
        if sur is None:
            return False
        self.screen.blit(sur, (x, y))
        return True
