"""pygame 渲染：地图、角色、敌人与 UI 绘制。

渲染入口只依赖状态机广播快照与地图数据，不读状态机；通过最小画布接口
（clear / rect / text）绘制，测试用记录画布即可，只有使用 ``PygameCanvas``
时才会 import pygame。
"""

from __future__ import annotations

import os as _os
from dataclasses import dataclass

from game import config
from game import session as session_module
from game import board as board_module
from game.combat import in_range_and_sight
from game.lobby import HOST_SEAT
from game.ui.theme import (
    DEFAULT_THEME,
    DARK_THEME,
    THEMES,
    Theme,
    active_theme,
    use_theme,
)

# 旧模块级颜色常量：仅供兼容既有测试/外部引用（默认主题的快照值）。
# 新代码请勿引用——绘制一律用 ``active_theme().xxx``，否则切主题后不会变色。
# 也正因如此，本文件内的绘制函数全部走 active_theme()，没有地方读这些别名。
BACKGROUND = DEFAULT_THEME.background
TILE_COLORS = DEFAULT_THEME.tile_colors
TILE_OUTLINE = DEFAULT_THEME.tile_outline
TEXT_COLOR = DEFAULT_THEME.text
MUTED = DEFAULT_THEME.muted
ACCENT = DEFAULT_THEME.accent
DANGER = DEFAULT_THEME.danger
PLAYER_COLOR = DEFAULT_THEME.player
BUTTON_COLOR = DEFAULT_THEME.button
PANEL_BG = DEFAULT_THEME.panel_bg
ENEMY_COLOR = DEFAULT_THEME.enemy
ENEMY_RANGED_COLOR = DEFAULT_THEME.enemy_ranged
ENEMY_DOWN_COLOR = DEFAULT_THEME.enemy_down
RANGE_HIGHLIGHT = DEFAULT_THEME.range_highlight
MY_SEAT_COLOR = DEFAULT_THEME.my_seat
OTHER_SEAT_COLOR = DEFAULT_THEME.other_seat
EXIT_BADGE_COLOR = DEFAULT_THEME.exit_badge
CARD_OUTLINE_COLOR = DEFAULT_THEME.card_outline

MARKER_SYMBOLS = {
    board_module.MARKER_SPAWN: "S",
    board_module.MARKER_EXIT: "E",
}

# ---- 角色素材（PR #44 已合入 assets/）----
_ASSETS_ROOT = _os.path.normpath(
    _os.path.join(_os.path.dirname(__file__), "..", "..", "..", "assets")
)
ROLE_ASSET_FILES = {
    "战士": "char_warrior.png",
    "游侠": "char_ranger.png",
    "法师": "char_mage.png",
    "医师": "char_medic.png",
}
ROLE_BG_FILES = {
    "战士": "bg_warrior.png",
    "游侠": "bg_ranger.png",
    "法师": "bg_mage.png",
    "医师": "bg_medic.png",
}
ROLE_BG_FALLBACK = {
    "战士": (61, 42, 26),    # #3d2a1a
    "游侠": (26, 61, 42),    # #1a3d2a
    "法师": (42, 26, 61),    # #2a1a3d
    "医师": (26, 61, 61),    # #1a3d3d
}
UNREADY_CARD_BG = DEFAULT_THEME.lobby_unready   # #0c0f10（未准备竖卡暗色底）


def role_asset_path(role):
    """角色职业名 → PNG 文件绝对路径；找不到返回 None。"""
    filename = ROLE_ASSET_FILES.get(role)
    if filename is None:
        return None
    path = _os.path.join(_ASSETS_ROOT, filename)
    return path if _os.path.isfile(path) else None


def role_background_path(role):
    """竖卡职业背景图路径（``assets/bg_*.png``）；图片还没提供时返回 None。"""
    filename = ROLE_BG_FILES.get(role)
    if filename is None:
        return None
    path = _os.path.join(_ASSETS_ROOT, filename)
    return path if _os.path.isfile(path) else None


def role_background_color(role):
    """竖卡职业背景的 fallback 渐变色（图片缺失时用）。"""
    return ROLE_BG_FALLBACK.get(role, ROLE_BG_FALLBACK["战士"])


# 面板里固定预留的名额；实际渲染/点击按「至少这么多、按快照数量放大」计算。
ENEMY_SLOTS = 4
PLAYER_SLOTS = 4
ENEMY_ROW_HEIGHT = 26
PLAYER_ROW_HEIGHT = 38
PLAYER_CARD_HEIGHT = 70          # v1.4 右侧信息卡：默认收起（spec 约 60–70px）
PLAYER_CARD_EXPANDED_HEIGHT = 150  # 展开六大属性后
PLAYER_CARD_GAP = 6
LOG_LINES = 6
LOG_LINE_HEIGHT = 20
BUTTON_HEIGHT = 32
HEADER_HEIGHT = 44
PLAYER_LABEL_GAP = 24


def player_card_heights(view, expanded=None):
    """每名玩家卡片的当前高度（展开六大属性的卡片更高）。"""
    expanded = set(expanded or ())
    return [
        PLAYER_CARD_EXPANDED_HEIGHT
        if player.get("seat") in expanded
        else PLAYER_CARD_HEIGHT
        for player in view.get("players", [])
    ]


@dataclass(frozen=True)
class Layout:
    """窗口布局：地图、面板、敌人行、玩家卡、按钮与日志的位置。"""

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
    player_cards: tuple = ()


def make_layout(
    chapter_map,
    *,
    tile_size=48,
    margin=16,
    panel_width=300,
    enemy_rows=ENEMY_SLOTS,
    player_rows=PLAYER_SLOTS,
    card_heights=None,
) -> Layout:
    """按地图尺寸与面板行数计算布局；渲染与输入共用同一份布局。

    面板行数默认按预留名额算；拿快照渲染/输入时应改用 ``layout_for_view``，
    它会按实际敌人/玩家数量放大，避免超出预留名额的行重叠。
    ``card_heights`` 是每名玩家信息卡的高度（收起/展开六大属性不同）。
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
    player_cards = []
    y = player_rows_y
    for height in (card_heights or [PLAYER_CARD_HEIGHT] * player_rows):
        player_cards.append((panel_x, y, panel_width, height))
        y += height + PLAYER_CARD_GAP
    button_y = y + 6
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
        player_cards=tuple(player_cards),
    )


def layout_for_view(chapter_map, view, *, expanded=None, **kwargs) -> Layout:
    """按快照里实际敌人/玩家数量放大面板预留行数，避免第 5 行起重叠。

    ``expanded`` 是已展开六大属性的 seat 集合（右侧信息卡更高）。
    """
    heights = player_card_heights(view, expanded)
    rows = max(PLAYER_SLOTS, len(view.get("players", [])))
    heights = heights + [PLAYER_CARD_HEIGHT] * max(0, rows - len(heights))
    return make_layout(
        chapter_map,
        enemy_rows=max(ENEMY_SLOTS, len(view.get("enemies", []))),
        player_rows=rows,
        card_heights=heights,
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


def _tile_rect(x: int, y: int, layout: Layout):
    return (
        layout.map_x + x * layout.tile_size,
        layout.map_y + y * layout.tile_size,
        layout.tile_size,
        layout.tile_size,
    )


def enemy_color(enemy):
    """敌人颜色：近战/远程可区分，倒地用灰色。"""
    theme = active_theme()
    if enemy.get("down"):
        return theme.enemy_down
    if int(enemy.get("range", 1) or 1) > 1:
        return theme.enemy_ranged
    return theme.enemy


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
    theme = active_theme()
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
        fill = theme.tile_colors.get(
            cell.terrain, theme.tile_colors[config.TERRAIN_PASSABLE]
        )
        canvas.rect(rx, ry, rw, rh, fill, theme.tile_outline)
        if (x, y) in highlight:
            canvas.rect(rx, ry, rw, rh, theme.range_highlight, None)
        if cell.event_id:
            canvas.text(rx + 13, ry + 11, "?", theme.accent, size=20)
        for row, marker in enumerate(cell.markers):
            if marker == board_module.MARKER_EXIT:
                # 撤离点用绿色 E 角标单独绘制（画在玩家之上，避免被站上去的玩家盖住）。
                continue
            canvas.text(
                rx + 4,
                ry + rh - 18 - row * 14,
                MARKER_SYMBOLS.get(marker, marker),
                theme.muted,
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
                                "X", theme.danger, size=28)
            else:
                # fallback：蓝方块
                canvas.rect(px + 6, py + 6, pw - 12, ph - 12, theme.player, None)
                canvas.text(px + 9, py + 6, player.get("name", "?"), theme.on_accent, size=12)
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
                theme.on_accent,
                size=12,
            )
        if (x, y) in exits:
            # 撤离点角标最后画：即使玩家站在撤离点格上也清晰可见。
            badge_x, badge_y = rx + rw - 24, ry + 4
            canvas.rect(badge_x, badge_y, 20, 20, theme.exit_badge, None)
            canvas.text(
                badge_x + 5, badge_y + 2,
                MARKER_SYMBOLS[board_module.MARKER_EXIT],
                theme.on_accent, size=14,
            )


def _draw_status(canvas, view, layout: Layout, your_seat=None):
    theme = active_theme()
    phase = view.get("phase", "")
    current = current_player(view)
    canvas.text(
        layout.map_x,
        layout.map_y - HEADER_HEIGHT,
        f"阶段：{phase}",
        theme.text,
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
        theme.text,
        size=16,
    )


# ---- v1.4 右侧信息卡 ----


ATTRIBUTE_ORDER = ("力量", "敏捷", "体质", "智力", "感知", "魅力")


def _pool_text(player, key, max_key):
    """体力/魔力这类「当前/上限」数值；字段缺失显示破折号。"""
    current = player.get(key)
    maximum = player.get(max_key)
    if current is None and maximum is None:
        return "—"
    left = "—" if current is None else current
    right = "—" if maximum is None else maximum
    return f"{left}/{right}"


def player_card_stats(player):
    """信息卡收起时显示的 7 个战斗常用值；字段缺失（旧快照）显示 —。

    「命中」取总命中修正（力量调整值 + 武器加成，GLOSSARY「命中修正」），
    「伤害」取伤害骰 + 力量调整值（GLOSSARY「伤害」）；快照没带武器字段时
    退回角色自身的 attack / strength。
    """

    def stat(key):
        value = player.get(key)
        return "—" if value is None else value

    hit = player.get("hit_bonus")
    if hit is None:
        hit = player.get("attack")
    dice = player.get("damage_dice")
    strength = player.get("strength")
    if dice:
        if strength is None:
            damage = dice
        else:
            damage = f"{dice}{int(strength):+d}"
    else:
        damage = "—" if strength is None else strength

    return {
        "hp": f"{player.get('hp', 0)}/{player.get('max_hp', 0)}",
        "ac": stat("ac"),
        "move": stat("move"),
        "hit": "—" if hit is None else hit,
        "damage": damage,
        "stamina": _pool_text(player, "stamina", "max_stamina"),
        "mana": _pool_text(player, "mana", "max_mana"),
    }


def player_status_tags(player, *, current_seat=None, your_seat=None,
                       ready_seats=None):
    """角色状态标签：我的角色 / 当前回合 / 已准备 / 倒地 / 已撤离。

    ``ready_seats`` 是等待房间快照里已准备的 seat 集合（对局快照本身不带
    ``ready``）；给了才会显示「已准备」。
    """
    tags = []
    seat = player.get("seat")
    if your_seat is not None and seat == your_seat:
        tags.append("我的角色")
    if current_seat is not None and seat == current_seat:
        tags.append("当前回合")
    if player.get("ready") or (ready_seats and seat in ready_seats):
        tags.append("已准备")
    if player.get("evacuated"):
        tags.append("已撤离")
    elif player.get("downed"):
        tags.append("倒地")
    return tags


def player_card_rect(index: int, layout: Layout) -> tuple[int, int, int, int]:
    """右侧信息卡第 index 张的矩形（渲染与输入共用）。"""
    if layout.player_cards and index < len(layout.player_cards):
        return layout.player_cards[index]
    return (
        layout.panel_x,
        layout.player_rows_y + index * layout.player_row_height,
        layout.panel_width,
        layout.player_row_height,
    )


def player_card_toggle_rect(index: int, layout: Layout) -> tuple[int, int, int, int]:
    """卡片右下角「▸ 属性 / ▾ 属性」的点击矩形。"""
    x, y, w, h = player_card_rect(index, layout)
    return (x + w - 62, y + h - 22, 58, 18)


def _draw_avatar(canvas, x, y, size, role):
    theme = active_theme()
    path = role_asset_path(role)
    if path and hasattr(canvas, "image") and canvas.image(x, y, path, size=size):
        return
    # 没有贴图（或记录画布不支持贴图）时用职业底色 + 职业首字占位。
    canvas.rect(x, y, size, size, role_background_color(role), theme.tile_outline)
    canvas.text(
        x + size // 2 - 8,
        y + size // 2 - 10,
        (role or "?")[:1],
        theme.on_accent,
        size=20,
    )


def lobby_ready_seats(lobby):
    """等待房间快照里「已准备」的 seat 集合。"""
    if not lobby:
        return set()
    return {
        seat.get("seat")
        for seat in lobby.get("seats", [])
        if seat.get("occupied") and seat.get("ready")
    }


def view_ready_seats(view):
    """快照里能读到的「已准备」seat 集合（欢迎快照带 ``lobby`` 时才有）。"""
    return lobby_ready_seats(view.get("lobby"))


def _draw_player_card(canvas, player, index, layout, *, expanded=False,
                      current_seat=None, your_seat=None, ready_seats=None):
    theme = active_theme()
    x, y, w, h = player_card_rect(index, layout)
    seat = player.get("seat")
    current = current_seat is not None and seat == current_seat
    mine = your_seat is not None and seat == your_seat
    fill = theme.my_seat if mine else theme.other_seat
    outline = theme.card_outline if current else theme.tile_outline
    canvas.rect(x, y, w, h, fill, outline)

    _draw_avatar(canvas, x + 8, y + 7, 56, player.get("role"))

    name = player.get("name", "")
    prefix = "★ " if mine else ""
    canvas.text(
        x + 70, y + 4,
        f"{prefix}{name}（seat {seat}）",
        theme.text,
        size=15,
    )
    badge = f"{player.get('role') or '职业未知'} · Lv{player.get('level', 1)}"
    canvas.text(x + 70, y + 23, badge, theme.muted, size=11)

    tags = player_status_tags(
        player, current_seat=current_seat, your_seat=your_seat,
        ready_seats=ready_seats,
    )
    if tags:
        canvas.text(
            x + 130, y + 23,
            "·".join(tags),
            theme.accent,
            size=11,
        )

    stats = player_card_stats(player)
    canvas.text(
        x + 70, y + 40,
        f"HP {stats['hp']}  AC {stats['ac']}  移动 {stats['move']}",
        theme.text,
        size=11,
    )
    canvas.text(
        x + 70, y + 54,
        f"命中 {stats['hit']}  伤害 {stats['damage']}"
        f"  体力 {stats['stamina']}  魔力 {stats['mana']}",
        theme.text,
        size=11,
    )

    if expanded:
        attributes = player.get("attributes") or {}
        cell_gap = 4
        inner_x = x + 8
        cell_w = (w - 16 - 2 * cell_gap) // 3
        for position, attribute in enumerate(ATTRIBUTE_ORDER[:6]):
            col, row = position % 3, position // 3
            cx = inner_x + col * (cell_w + cell_gap)
            cy = y + 76 + row * 26
            canvas.rect(cx, cy, cell_w, 22, theme.card_bg, theme.tile_outline)
            canvas.text(
                cx + 8, cy + 4,
                f"{attribute} {attributes.get(attribute, '—')}",
                theme.text,
                size=11,
            )

    toggle = "▾ 属性" if expanded else "▸ 属性"
    tx, ty, _tw, _th = player_card_toggle_rect(index, layout)
    canvas.text(tx + 6, ty + 4, toggle, theme.accent, size=11)


def _draw_panel(canvas, view, layout: Layout, your_seat=None, expanded=None, current_seat=None):
    theme = active_theme()
    expanded = set(expanded or ())
    canvas.rect(
        layout.panel_x, 0, layout.panel_width + 8, layout.height, theme.panel_bg, None
    )
    canvas.text(layout.panel_x, 16, "战斗面板", theme.text, size=20)

    for enemy in view.get("enemies", []):
        index = enemy.get("index", 0)
        row_x, row_y, row_w, row_h = enemy_row_rect(index, layout)
        fill = theme.enemy_row_down if enemy.get("down") else theme.enemy_row
        canvas.rect(row_x, row_y, row_w, row_h, fill, theme.tile_outline)
        if enemy.get("down"):
            state = "倒地"
        else:
            state = f"HP {enemy.get('hp', 0)}/{enemy.get('max_hp', 0)}"
        boss = "（Boss）" if enemy.get("boss") else ""
        canvas.text(
            row_x + 6,
            row_y + 4,
            f"[{index}] {enemy.get('name', '')}{boss} {state}",
            theme.text,
            size=14,
        )

    canvas.text(
        layout.panel_x,
        layout.player_rows_y - 20,
        "队伍（点击治疗 / 复活）",
        theme.text,
        size=16,
    )
    for index, player in enumerate(view.get("players", [])):
        _draw_player_card(
            canvas,
            player,
            index,
            layout,
            expanded=player.get("seat") in expanded,
            current_seat=current_seat,
            your_seat=your_seat,
            ready_seats=view_ready_seats(view),
        )

    bx, by, bw, bh = layout.end_turn_rect
    canvas.rect(bx, by, bw, bh, theme.button, theme.tile_outline)
    canvas.text(bx + 80, by + 8, "结束回合（Enter）", theme.text, size=14)

    hint = ability_hint(view)
    if hint:
        canvas.text(layout.panel_x, by + bh + 10, hint, theme.muted, size=12)

    for offset, entry in enumerate(view.get("log", [])[-LOG_LINES:]):
        canvas.text(
            layout.panel_x,
            layout.log_y + offset * LOG_LINE_HEIGHT,
            str(entry),
            theme.muted,
            size=13,
        )

    if view.get("phase") == session_module.PHASE_OVER:
        outcome = view.get("outcome", "对局结束")
        # 深灰遮罩（盖住对局画面）
        canvas.rect(0, 0, layout.width, layout.height, theme.end_overlay, None)
        # 居中大号标题
        canvas.text(layout.width // 2 - 120, layout.height // 2 - 96,
                    f"对局结束：{outcome}", theme.end_title, size=36)
        detail = end_detail(view)
        if detail:
            canvas.text(layout.width // 2 - 120, layout.height // 2 - 52,
                        detail, theme.muted, size=16)
        # 两个按钮（用 over_button_rects 统一计算）
        rect_menu, rect_quit = over_button_rects(layout)
        canvas.rect(*rect_menu, theme.button, theme.tile_outline)
        canvas.text(rect_menu[0] + 28, rect_menu[1] + 8, "返回主菜单", theme.text, size=14)
        canvas.rect(*rect_quit, theme.button, theme.tile_outline)
        canvas.text(rect_quit[0] + 56, rect_quit[1] + 8, "退出", theme.text, size=14)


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


def render(canvas, view, chapter_map, *, layout=None, your_seat=None,
           expanded=None) -> Layout:
    """把快照画到画布上；返回实际使用的布局（输入层可复用）。

    ``expanded`` 是已展开六大属性的 seat 集合；布局需要在调用前按它算好，
    否则展开后的卡片会互相重叠（见 ``layout_for_view``）。
    """
    expanded = set(expanded or ())
    if layout is None:
        layout = layout_for_view(chapter_map, view, expanded=expanded)
    canvas.clear(active_theme().background)
    _draw_status(canvas, view, layout, your_seat=your_seat)
    _draw_map(canvas, chapter_map, view, layout)
    _draw_panel(
        canvas, view, layout, your_seat=your_seat,
        expanded=expanded, current_seat=view.get("current_seat"),
    )
    return layout


# ---- 大厅渲染 / 交互 ----


@dataclass(frozen=True)
class LobbyLayout:
    """等待房间布局：竖卡、房间码、复制/准备/开始按钮的位置。"""

    width: int
    height: int
    card_y: int
    card_width: int
    card_height: int
    cards: tuple
    prepare_rect: tuple[int, int, int, int]
    start_rect: tuple[int, int, int, int]
    copy_rect: tuple[int, int, int, int]
    code_y: int


def make_lobby_layout(capacity=4) -> LobbyLayout:
    capacity = max(1, capacity)
    margin = 40
    card_y = 90
    card_width = 160
    card_height = 224  # 约 5:7
    card_gap = 20
    cards_width = capacity * card_width + (capacity - 1) * card_gap
    width = max(cards_width + margin * 2, 720)
    start_x = (width - cards_width) // 2
    cards = tuple(
        (start_x + index * (card_width + card_gap), card_y, card_width, card_height)
        for index in range(capacity)
    )
    code_y = card_y + card_height + 24
    button_y = code_y + 32 + 22
    prepare_x = width // 2 - 210
    return LobbyLayout(
        width=width,
        height=button_y + 44 + 12 + 28,
        card_y=card_y,
        card_width=card_width,
        card_height=card_height,
        cards=cards,
        prepare_rect=(prepare_x, button_y, 200, 44),
        start_rect=(width // 2 + 10, button_y, 200, 44),
        # 「复制」按钮放在房间码最右端。
        copy_rect=(width - margin - 90, code_y - 4, 90, 32),
        code_y=code_y,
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


def lobby_card_rect(index: int, layout: LobbyLayout) -> tuple[int, int, int, int]:
    """等待房间第 index 张竖卡的矩形（渲染与输入共用）。"""
    if index < len(layout.cards):
        return layout.cards[index]
    return (0, 0, 0, 0)


def lobby_seat_text(seat, player=None, your_seat=None):
    """单个 seat 的说明文字（控制台/提示用）：名字、准备状态与占用情况。"""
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


def _draw_role_gradient(canvas, rect, role):
    """竖卡职业渐变 fallback：没有 bg_*.png 时用（战士棕/游侠绿/法师紫/医师青）。"""
    x, y, w, h = rect
    base = role_background_color(role)
    steps = 8
    for step in range(steps):
        shade = 0.55 + 0.45 * step / max(1, steps - 1)
        fill = tuple(int(channel * shade) for channel in base)
        band_y = y + step * h // steps
        band_h = y + (step + 1) * h // steps - band_y
        canvas.rect(x, band_y, w, band_h, fill, None)


def _draw_vertical_card(canvas, rect, seat, player, *, your_seat=None):
    """画一张等待房间竖卡：Host 边框/创建者、已准备职业背景、未准备暗色、空位。"""
    theme = active_theme()
    x, y, w, h = rect
    number = seat.get("seat")
    occupied = bool(seat.get("occupied"))
    host = number == HOST_SEAT
    ready = occupied and bool(seat.get("ready"))
    role = (player or {}).get("role") or ""

    if not occupied:
        canvas.rect(x, y, w, h, theme.lobby_unready, theme.tile_outline)
        canvas.rect(x + 8, y + 12, w - 16, h - 24, theme.card_bg, None)
        canvas.text(x + w // 2 - 14, y + h // 2 - 30, "＋", theme.muted, size=40)
        canvas.text(x + w // 2 - 34, y + h // 2 + 26, "坑位暂空", theme.muted, size=14)
        return

    if ready:
        background = role_background_path(role)
        drawn = False
        if background and hasattr(canvas, "image"):
            try:
                drawn = canvas.image(
                    x, y, background, size=w, width=w, height=h
                )
            except TypeError:
                # 记录画布/旧画布的 image 只有 size 参数。
                drawn = canvas.image(x, y, background, size=min(w, h))
        if not drawn:
            _draw_role_gradient(canvas, (x, y, w, h), role)
    else:
        canvas.rect(x, y, w, h, theme.lobby_unready, theme.tile_outline)

    # Host 青色边框画在背景之上，任何状态都醒目。
    if host:
        canvas.rect(x, y, w, h, None, theme.card_outline)

    if host:
        canvas.rect(x + 8, y + 8, 64, 22, theme.card_outline, None)
        canvas.text(x + 16, y + 11, "创建者", theme.host_badge_text, size=12)

    name = (player or {}).get("name") or f"seat {number}"
    if ready:
        name_color = theme.card_text_on_bg
        state_color = theme.card_text_muted_on_bg
    else:
        name_color = theme.text
        state_color = theme.muted
    canvas.text(x + 12, y + h - 62, name, name_color, size=16)
    if ready:
        state_text = f"{role} · 已准备" if role else "已准备"
    else:
        state_text = "未准备"
    canvas.text(x + 12, y + h - 38, state_text, state_color, size=13)
    if your_seat is not None and number == your_seat:
        canvas.text(x + w - 44, y + h - 62, "我", theme.card_outline, size=12)


def render_lobby(canvas, lobby, *, players=None, your_seat=None, notice=None,
                 room_code=None) -> LobbyLayout:
    """渲染等待房间：四张竖卡、Host 标记、房间码/复制、准备与开始按钮。"""
    theme = active_theme()
    layout = make_lobby_layout(lobby_capacity(lobby))
    canvas.clear(theme.background)
    canvas.text(40, 24, "等待房间", theme.text, size=24)

    by_seat = {player.get("seat"): player for player in (players or [])}
    for index, seat in enumerate(lobby.get("seats", [])):
        _draw_vertical_card(
            canvas,
            lobby_card_rect(index, layout),
            seat,
            by_seat.get(seat.get("seat")),
            your_seat=your_seat,
        )

    code = room_code or "—"
    canvas.text(40, layout.code_y, f"房间码：{code}", theme.text, size=16)
    cx, cy, cw, ch = layout.copy_rect
    canvas.rect(cx, cy, cw, ch, theme.button, theme.tile_outline)
    canvas.text(cx + 28, cy + 8, "复制", theme.text, size=14)

    if your_seat is not None and your_seat != HOST_SEAT:
        prepare_rect = layout.prepare_rect
        canvas.rect(
            prepare_rect[0], prepare_rect[1], prepare_rect[2], prepare_rect[3],
            theme.button, theme.tile_outline,
        )
        canvas.text(
            prepare_rect[0] + 48, prepare_rect[1] + 10,
            "准备 / 取消", theme.text, size=16,
        )
    if your_seat == HOST_SEAT:
        start_rect = layout.start_rect
        fill = theme.accent if lobby.get("can_start") else theme.muted
        canvas.rect(
            start_rect[0], start_rect[1], start_rect[2], start_rect[3],
            fill, theme.tile_outline,
        )
        canvas.text(
            start_rect[0] + 52, start_rect[1] + 10,
            "开始游戏", theme.on_accent, size=16,
        )
    if notice:
        canvas.text(
            40, layout.prepare_rect[1] + layout.prepare_rect[3] + 12,
            notice, theme.danger, size=14,
        )
    return layout


def render_notice(canvas, text, *, layout=None, title=None):
    """在画布上画错误 / 断线提示（联机入口用）。

    给了 layout 时从地图原点（窗口内容区左上）开始画，否则用默认边距。
    """
    theme = active_theme()
    canvas.clear(theme.background)
    x, y = (layout.map_x, layout.map_y) if layout is not None else (24, 24)
    if title:
        canvas.text(x, y, title, theme.text, size=22)
        y += 36
    canvas.text(x, y, text, theme.danger, size=16)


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

    def image(self, x, y, path, *, size=48, width=None, height=None):
        """加载图片并 blit 到 (x,y)。

        默认缩成 size×size；给了 ``width`` / ``height`` 时按竖向卡片尺寸拉伸。
        找不到文件返回 False（调用方 fallback）。
        """
        import os
        pygame = self._pygame
        if not hasattr(self, "_images"):
            self._images = {}
        target = (width or size, height or size)
        cache_key = (path, target)
        if cache_key not in self._images:
            if not path or not os.path.isfile(path):
                self._images[cache_key] = None
            else:
                try:
                    sur = pygame.image.load(path).convert_alpha()
                    self._images[cache_key] = pygame.transform.scale(sur, target)
                except Exception:
                    self._images[cache_key] = None
        sur = self._images[cache_key]
        if sur is None:
            return False
        self.screen.blit(sur, (x, y))
        return True
