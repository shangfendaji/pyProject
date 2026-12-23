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
from game.enemy import get_enemy_template
from game.lobby import HOST_SEAT
from game.ui import popup as ui_popup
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

# 事件弹窗插图：事件 id -> assets/ 下的文件名（1184×400，约 3:1）。
# 缺图的事件保持「事件插图」占位，不影响弹窗布局。
EVENT_IMAGE_FILES = {
    "E_001": "event_campfire.png",       # 废弃营火
    "E_002": "event_trap.png",           # 绊索陷阱
    "E_003": "event_ambush.png",         # 林中伏兵
    "E_004": "event_stone.png",          # 古老石碑
    "E_005": "event_chest.png",          # 神秘宝箱
    "E_006": "event_hut.png",            # 猎人小屋
    "E_BOSS": "event_boss.png",          # 迷雾中的巨影
    "DEBUG_CHECK": "event_stone.png",    # F5 调试样例（与石碑同图）
}


def event_image_path(event_id):
    """事件 id → 弹窗插图绝对路径；没有配图或文件缺失时返回 None。"""
    filename = EVENT_IMAGE_FILES.get(event_id)
    if filename is None:
        return None
    path = _os.path.join(_ASSETS_ROOT, filename)
    return path if _os.path.isfile(path) else None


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


# ---- 敌人素材（v1.4）：敌人名 -> assets/ 下的立绘（96×96 透明底）----
# 地图格按 tile 尺寸贴，右侧敌人行头像按 34 贴；缺图退回色块 + 名字首字。
ENEMY_ASSET_FILES = {
    "杂兵": "enemy_grunt.png",
    "射手": "enemy_shooter.png",
    "Boss": "enemy_boss.png",
}


def enemy_asset_path(name):
    """敌人名 → 立绘绝对路径；没有素材或文件缺失时返回 None。"""
    filename = ENEMY_ASSET_FILES.get(name)
    if filename is None:
        return None
    path = _os.path.join(_ASSETS_ROOT, filename)
    return path if _os.path.isfile(path) else None


# 面板里固定预留的名额；实际渲染/点击按「至少这么多、按快照数量放大」计算。
ENEMY_SLOTS = 4
PLAYER_SLOTS = 4
ENEMY_ROW_HEIGHT = 52          # v1.4：敌人行带头像 + 两行基础属性，与玩家卡同风格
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
    panel_width=340,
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
        tile = layout.tile_size
        for index, player in enumerate(players):
            # 同格多人时错开叠放，保证每个人都与站位可见。
            offset = index * 5
            px = rx + offset
            py = ry + offset
            pw = rw - offset
            ph = rh - offset
            asset = role_asset_path(player.get("role"))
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
            ex = rx + 4 + offset
            ey = ry + 4 + offset
            size = tile - 8 - offset * 2
            asset = enemy_asset_path(enemy.get("name"))
            if asset and hasattr(canvas, "image") and canvas.image(ex, ey, asset, size=size):
                # 贴图成功：倒地（死亡）叠红叉，与玩家倒地的画法一致。
                if enemy.get("down"):
                    canvas.text(
                        ex + size // 2 - 6, ey + size // 2 - 10,
                        "X", theme.danger, size=28,
                    )
                continue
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
    """卡片右上角「展开属性 / 收起属性」的点击矩形。

    放右上角而不是右下角：折叠卡片只有 70px 高，右下角正是「命中/伤害/
    体力/魔力」那一行，过去的右下角按钮会把数值压在按钮下面。热区做到
    72×20，玩家不必精确点到两个字形上。
    """
    x, y, w, _h = player_card_rect(index, layout)
    return (x + w - 76, y + 1, 72, 20)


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


# 等待房间竖卡的「角色状态」三态文案（spec 3.1 / 3.6）。
CREATION_PENDING = "待创建"
CREATION_DONE = "已创建"
CREATION_RECOVERED = "已恢复"


def lobby_seat_name(seat):
    """竖卡标题：报的名称 → 默认「玩家N」（与服务器兜底一致）。

    没报名称的座位在服务器侧按「玩家N」建角色，所以竖卡与创建页都用同一个
    兜底名，避免「seat 3」和「玩家3」两种叫法。
    """
    return seat.get("name") or f"玩家{seat.get('seat')}"


def lobby_creation_state(seat):
    """竖卡的「角色状态」三态：已创建 / 已恢复 / 待创建（空位返回 None）。

    没报名称的座位也能创建（服务器按「玩家N」建角色），所以占比位就显示
    待创建，不再按名称有无跳过。
    """
    if not seat.get("occupied"):
        return None
    if seat.get("created"):
        return CREATION_DONE
    if seat.get("has_save"):
        return CREATION_RECOVERED
    return CREATION_PENDING


def lobby_can_start(lobby):
    """Host 的「开始游戏」是否可点：全员准备，且占用座位已就绪。

    「已就绪」= 已创建（``character_created``）或读档命中存档（``has_save``）。
    没报名称的座位按「玩家N」建角色、也能进创建页，但服务器不把它算进开局
    门槛（控制台模式没有创建入口），这里与服务器保持同一口径。
    """
    if not lobby or not lobby.get("can_start"):
        return False
    return all(
        seat.get("created") or seat.get("has_save") or not seat.get("name")
        for seat in lobby.get("seats", [])
        if seat.get("occupied")
    )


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

    # 折叠态只有 70px 高，四行文字都必须按卡片宽度裁剪：
    # 「展开属性」固定在右上角，名称行给它让位，避免右下角压住数值行。
    inner_x = x + 70
    inner_w = w - 70 - 8
    toggle_w = 84
    name = player.get("name", "")
    prefix = "★ " if mine else ""
    canvas.text(
        inner_x, y + 4,
        fit_text(f"{prefix}{name}（seat {seat}）", 15, inner_w - toggle_w),
        theme.text,
        size=15,
    )
    badge = f"{player.get('role') or '职业未知'} · Lv{player.get('level', 1)}"
    canvas.text(inner_x, y + 23, badge, theme.muted, size=11)

    tags = player_status_tags(
        player, current_seat=current_seat, your_seat=your_seat,
        ready_seats=ready_seats,
    )
    if tags:
        # 标签紧跟在「职业 · Lv」后面，位置按徽标实际宽度算，不再写死偏移。
        tags_x = inner_x + _approx_text_width(badge, 11) + 8
        label = fit_text("·".join(tags), 11, x + w - 8 - tags_x)
        if label:
            canvas.text(tags_x, y + 23, label, theme.accent, size=11)

    stats = player_card_stats(player)
    canvas.text(
        inner_x, y + 38,
        fit_text(f"HP {stats['hp']}  AC {stats['ac']}  移动 {stats['move']}",
                 11, inner_w),
        theme.text,
        size=11,
    )
    canvas.text(
        inner_x, y + 52,
        fit_text(f"命中 {stats['hit']}  伤害 {stats['damage']}"
                 f"  体力 {stats['stamina']}  魔力 {stats['mana']}",
                 11, inner_w),
        theme.text,
        size=11,
    )

    if expanded:
        attributes = player.get("attributes") or {}
        cell_gap = 4
        cell_x = x + 8
        cell_w = (w - 16 - 2 * cell_gap) // 3
        for position, attribute in enumerate(ATTRIBUTE_ORDER[:6]):
            col, row = position % 3, position // 3
            cx = cell_x + col * (cell_w + cell_gap)
            cy = y + 76 + row * 26
            canvas.rect(cx, cy, cell_w, 22, theme.card_bg, theme.tile_outline)
            canvas.text(
                cx + 8, cy + 4,
                f"{attribute} {attributes.get(attribute, '—')}",
                theme.text,
                size=11,
            )

    toggle = "收起属性" if expanded else "展开属性"
    tx, ty, tw, _th = player_card_toggle_rect(index, layout)
    canvas.text(
        tx + tw - _approx_text_width(toggle, 11) - 4,
        ty + 3,
        toggle,
        theme.accent,
        size=11,
    )


def enemy_card_stats(enemy):
    """敌人面板要展示的基础属性：AC / 命中 / 伤害骰。

    敌人的数值不在快照里（协议只带 HP），按名字回查 `config.ENEMIES`
    模板；未知名字返回空字典，界面只显示 HP 与名字。移动力属于 AI 内部
    决策，玩家不需要看，故不展示。
    """
    try:
        template = get_enemy_template(enemy.get("name", ""))
    except ValueError:
        return {}
    return {
        "ac": template.get("ac"),
        "attack": template.get("attack"),
        "damage": template.get("damage_dice"),
    }


def _draw_enemy_row(canvas, enemy, index, layout):
    """敌人行：头像 + 名字 + HP/AC + 命中/伤害，风格对齐玩家卡。"""
    theme = active_theme()
    row_x, row_y, row_w, row_h = enemy_row_rect(index, layout)
    down = bool(enemy.get("down"))
    fill = theme.enemy_row_down if down else theme.enemy_row
    canvas.rect(row_x, row_y, row_w, row_h, fill, theme.tile_outline)

    # 敌人头像：有立绘（assets/enemy_*.png）就贴图，缺图退回阵营底色方块 + 首字。
    avatar = 34
    ax, ay = row_x + 6, row_y + 6
    art = enemy_asset_path(enemy.get("name"))
    if not (art and hasattr(canvas, "image") and canvas.image(ax, ay, art, size=avatar)):
        canvas.rect(ax, ay, avatar, avatar, enemy_color(enemy), theme.tile_outline)
        canvas.text(
            ax + avatar // 2 - 7,
            ay + avatar // 2 - 9,
            (enemy.get("name") or "?")[:1],
            theme.on_accent,
            size=16,
        )

    text_x = row_x + 6 + avatar + 8
    text_w = row_x + row_w - 6 - text_x
    boss = "（Boss）" if enemy.get("boss") else ""
    canvas.text(
        text_x, row_y + 4,
        fit_text(f"[{index}] {enemy.get('name', '')}{boss}", 14, text_w),
        theme.text,
        size=14,
    )
    stats = enemy_card_stats(enemy)
    state = "倒地" if down else f"HP {enemy.get('hp', 0)}/{enemy.get('max_hp', 0)}"
    ac = "—" if stats.get("ac") is None else stats["ac"]
    canvas.text(
        text_x, row_y + 22,
        fit_text(f"{state}  AC {ac}", 11, text_w),
        theme.text,
        size=11,
    )
    attack = stats.get("attack")
    damage = stats.get("damage") or "—"
    hit = "—" if attack is None else f"{int(attack):+d}"
    canvas.text(
        text_x, row_y + 36,
        fit_text(f"命中 {hit}  伤害 {damage}", 11, text_w),
        theme.muted,
        size=11,
    )


def _draw_panel(canvas, view, layout: Layout, your_seat=None, expanded=None, current_seat=None):
    theme = active_theme()
    expanded = set(expanded or ())
    canvas.rect(
        layout.panel_x, 0, layout.panel_width + 8, layout.height, theme.panel_bg, None
    )
    canvas.text(layout.panel_x, 16, "战斗面板", theme.text, size=20)

    for enemy in view.get("enemies", []):
        _draw_enemy_row(canvas, enemy, enemy.get("index", 0), layout)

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
        canvas.text(
            layout.panel_x, by + bh + 10,
            fit_text(hint, 12, layout.panel_width - 8),
            theme.muted, size=12,
        )

    # 日志按面板宽度折行后再取最后 LOG_LINES 行：日志里带技能名与掷骰明细，
    # 单行常常超过 300px，直接画会溢到窗口外。
    log_lines = []
    for entry in view.get("log", []):
        log_lines.extend(wrap_text(entry, 13, layout.panel_width - 8))
    for offset, line in enumerate(log_lines[-LOG_LINES:]):
        canvas.text(
            layout.panel_x,
            layout.log_y + offset * LOG_LINE_HEIGHT,
            line,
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


LOBBY_MARGIN = 48
LOBBY_CARD_WIDTH = 190
LOBBY_CARD_HEIGHT = 266      # 约 5:7（spec 3.1）
LOBBY_CARD_GAP = 24
LOBBY_TITLE_Y = 30
LOBBY_CARDS_Y = 108
LOBBY_BUTTON_W = 220
LOBBY_BUTTON_H = 48
LOBBY_MIN_WIDTH = 900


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
    divider_y: int


def make_lobby_layout(capacity=4) -> LobbyLayout:
    """等待房间布局：顶部标题 → 居中竖卡 → 分隔线 → 房间码 → 按钮 → 提示。

    竖卡按容量横向居中排列（4 人房 4 张），窗口最小 900 宽，避免 2 人房
    时卡片挤在左上、右侧留一大片空白。
    """
    capacity = max(1, capacity)
    cards_width = capacity * LOBBY_CARD_WIDTH + (capacity - 1) * LOBBY_CARD_GAP
    width = max(cards_width + 2 * LOBBY_MARGIN, LOBBY_MIN_WIDTH)
    start_x = (width - cards_width) // 2
    cards = tuple(
        (
            start_x + index * (LOBBY_CARD_WIDTH + LOBBY_CARD_GAP),
            LOBBY_CARDS_Y,
            LOBBY_CARD_WIDTH,
            LOBBY_CARD_HEIGHT,
        )
        for index in range(capacity)
    )
    divider_y = LOBBY_CARDS_Y + LOBBY_CARD_HEIGHT + 16
    code_y = divider_y + 24
    button_y = code_y + 46
    button_x = (width - LOBBY_BUTTON_W) // 2
    return LobbyLayout(
        width=width,
        height=button_y + LOBBY_BUTTON_H + 16 + 28 + 24,
        card_y=LOBBY_CARDS_Y,
        card_width=LOBBY_CARD_WIDTH,
        card_height=LOBBY_CARD_HEIGHT,
        cards=cards,
        prepare_rect=(button_x, button_y, LOBBY_BUTTON_W, LOBBY_BUTTON_H),
        start_rect=(button_x, button_y, LOBBY_BUTTON_W, LOBBY_BUTTON_H),
        # 「复制」按钮放在房间码最右端。
        copy_rect=(width - LOBBY_MARGIN - 96, code_y - 4, 96, 32),
        code_y=code_y,
        divider_y=divider_y,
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


def _approx_text_width(text, size):
    """粗估文本宽度：CJK 按字号宽、ASCII 按约 0.55 字号宽（无需字体度量）。"""
    return sum(size if ord(char) > 127 else int(size * 0.55) for char in text)


def _centered_text_x(rect, text, size):
    """让一行文字在矩形里水平居中（渲染层没有字体度量，用粗估宽度）。"""
    x, _y, w, _h = rect
    return x + (w - _approx_text_width(text, size)) // 2


def fit_text(text, size, max_width):
    """把文本裁到 max_width 内，超出时在结尾补「…」。

    面板是固定宽度，日志/属性行又可能很长（技能名 + 掷骰明细），必须按
    估算宽度裁剪，否则文字会画到面板外、盖住别的控件。
    """
    text = str(text)
    if max_width <= 0:
        return ""
    if _approx_text_width(text, size) <= max_width:
        return text
    budget = max_width - _approx_text_width("…", size)
    used = 0
    kept = []
    for char in text:
        width = size if ord(char) > 127 else int(size * 0.55)
        if used + width > budget:
            break
        kept.append(char)
        used += width
    return "".join(kept) + "…"


def wrap_text(text, size, max_width):
    """按估算宽度折行，返回行列表（空文本返回空列表）。

    日志区只有固定几行高，宁可折行多占一行，也不让单行溢出面板。
    中文逐字折；英文尽量在空格处断，避免把 ``power_strike`` 拦腰劈开。
    """
    lines = _wrap_split(str(text), size, max_width)
    # 兜底：超长无空格串（纯英文 id）退回按字符硬切，保证不超宽。
    result = []
    for line in lines:
        if max_width <= 0 or _approx_text_width(line, size) <= max_width:
            result.append(line)
            continue
        current = ""
        for char in line:
            if current and _approx_text_width(current + char, size) > max_width:
                result.append(current)
                current = char
            else:
                current += char
        if current:
            result.append(current)
    return result


def _wrap_split(text, size, max_width):
    """先按空格优先断行；无法断词时退回逐字折。"""
    if not text:
        return []
    if max_width <= 0:
        return [text]
    lines = []
    current = ""
    for char in text:
        candidate = current + char
        if current and _approx_text_width(candidate, size) > max_width:
            cut = current.rfind(" ")
            if cut > 0 and not char.isspace():
                lines.append(current[:cut])
                current = current[cut + 1:] + char
            else:
                lines.append(current)
                current = char
        else:
            current = candidate
    if current:
        lines.append(current)
    return lines


def _draw_lobby_role_art(canvas, rect, role):
    """在竖卡上画角色立绘（顶部徽标与底部信息条之间的区域居中）。

    没有素材或画布不支持图片时静默跳过，卡片仍有渐变/暗底兜底。
    """
    path = role_asset_path(role) if role else None
    if not path or not hasattr(canvas, "image"):
        return
    x, y, w, h = rect
    top = y + 44                 # 让开「创建者 / 我」两枚徽标
    bottom = y + h - 100         # 让开底部名字/职业/状态信息条
    size = min(w - 24, bottom - top)
    if size < 32:
        return
    canvas.image(
        x + (w - size) // 2,
        top + (bottom - top - size) // 2,
        path,
        size=size,
    )


def _draw_info_band(canvas, x, y, w, h, color):
    """卡片底部信息带：自上而下逐级加深的半透明底，立绘能透出来。

    画布没有 alpha 能力（记录画布/旧画布）时退回不透明整条，保证文字可读。
    """
    steps = (150, 175, 200, 220)
    alpha_rect = getattr(canvas, "rect_alpha", None)
    band_h = h // len(steps)
    for index, alpha in enumerate(steps):
        top = y + index * band_h
        height = h - index * band_h if index == len(steps) - 1 else band_h
        if callable(alpha_rect):
            alpha_rect(x, top, w, height, color, alpha)
        else:
            canvas.rect(x, top, w, height, color, None)


def _draw_unready_scrim(canvas, rect):
    """未准备蒙版：在同张立绘上压一层暗色，状态可辨又不丢立绘。"""
    x, y, w, h = rect
    color = active_theme().lobby_unready
    alpha_rect = getattr(canvas, "rect_alpha", None)
    if callable(alpha_rect):
        alpha_rect(x, y, w, h, color, 170)
    else:
        canvas.rect(x, y, w, h, color, None)


def _draw_vertical_card(canvas, rect, seat, player, *, your_seat=None):
    """画一张等待房间竖卡：Host 边框/创建者、已准备职业背景、未准备暗色、空位。"""
    theme = active_theme()
    x, y, w, h = rect
    number = seat.get("seat")
    occupied = bool(seat.get("occupied"))
    host = number == HOST_SEAT
    ready = occupied and bool(seat.get("ready"))
    # 职业以大厅座位上的 role 为准（服务器写的是玩家实际选的职业）；
    # 老快照没有该字段时退回对局快照里的角色。
    role = seat.get("role") or (player or {}).get("role") or ""

    if not occupied:
        # 空位：一块干净的面板 + 居中的「＋ / 坑位暂空」，不再套白色内层。
        canvas.rect(x, y, w, h, theme.panel_bg, theme.tile_outline)
        plus = "＋"
        canvas.text(
            _centered_text_x(rect, plus, 40), y + h // 2 - 44,
            plus, theme.muted, size=40,
        )
        empty = "坑位暂空"
        canvas.text(
            _centered_text_x(rect, empty, 14), y + h // 2 + 16,
            empty, theme.muted, size=14,
        )
        return

    # 准备前后统一用高清职业大图（assets/bg_*.png）：先渐变打底，再铺满立绘；
    # 未准备在立绘上叠一层暗色蒙版区分状态（spec 3.1 的「未准备显示暗色底」）。
    _draw_role_gradient(canvas, (x, y, w, h), role)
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
        # 没有大图素材时退回方形角色图，至少能看到是谁。
        if not ready:
            canvas.rect(x, y, w, h, theme.lobby_unready, theme.tile_outline)
        _draw_lobby_role_art(canvas, (x, y, w, h), role)
    elif not ready:
        _draw_unready_scrim(canvas, (x, y, w, h))

    # Host 青色边框画在背景之上，任何状态都醒目。
    if host:
        canvas.rect(x, y, w, h, None, theme.card_outline)

    if host:
        badge = (x + 10, y + 10, 68, 24)
        canvas.rect(*badge, theme.card_outline, None)
        canvas.text(
            _centered_text_x(badge, "创建者", 12), y + 15,
            "创建者", theme.host_badge_text, size=12,
        )
    if your_seat is not None and number == your_seat:
        mine = (x + w - 42, y + 10, 32, 24)
        canvas.rect(*mine, theme.card_outline, None)
        canvas.text(
            _centered_text_x(mine, "我", 12), y + 15,
            "我", theme.host_badge_text, size=12,
        )

    # 卡片底部信息区：半透明渐深的底色，立绘透出来同时保证文字可读。
    _draw_info_band(canvas, x, y + h - 96, w, 96, theme.lobby_unready)

    name = (
        seat.get("name")
        or (player or {}).get("name")
        or lobby_seat_name(seat)
    )
    # 已准备用职业背景、未准备用暗色底（#0c0f10）：两种都是深色，文字统一用浅色。
    name_color = theme.card_text_on_bg
    state_color = theme.card_text_muted_on_bg
    text_x = x + 14
    canvas.text(text_x, y + h - 82, name, name_color, size=18)
    if ready:
        state_text = f"{role} · 已准备" if role else "已准备"
    else:
        state_text = "未准备"
    canvas.text(text_x, y + h - 54, state_text, state_color, size=13)
    creation = lobby_creation_state(seat)
    if creation:
        canvas.text(text_x, y + h - 30, f"角色：{creation}", state_color, size=12)


def render_lobby(canvas, lobby, *, players=None, your_seat=None, notice=None,
                 room_code=None) -> LobbyLayout:
    """渲染等待房间：标题 + 模式徽标 → 居中竖卡 → 分隔线 → 房间码/复制 → 按钮。"""
    theme = active_theme()
    layout = make_lobby_layout(lobby_capacity(lobby))
    canvas.clear(theme.background)
    canvas.text(LOBBY_MARGIN, LOBBY_TITLE_Y, "等待房间", theme.text, size=28)

    # 读档房 / 新开局（spec 3.5）：右上角小徽标，不干扰主标题。
    mode = lobby.get("mode")
    if mode:
        mode_label = "加载存档" if mode == "load" else "新开游戏"
        chip = (layout.width - LOBBY_MARGIN - 112, LOBBY_TITLE_Y + 2, 112, 30)
        canvas.rect(*chip, theme.panel_bg, theme.tile_outline)
        canvas.text(
            _centered_text_x(chip, mode_label, 14), chip[1] + 7,
            mode_label, theme.muted, size=14,
        )

    by_seat = {player.get("seat"): player for player in (players or [])}
    for index, seat in enumerate(lobby.get("seats", [])):
        _draw_vertical_card(
            canvas,
            lobby_card_rect(index, layout),
            seat,
            by_seat.get(seat.get("seat")),
            your_seat=your_seat,
        )

    # 卡片区与底部操作区之间用一条细分隔线拉开层级。
    canvas.rect(
        LOBBY_MARGIN, layout.divider_y,
        layout.width - 2 * LOBBY_MARGIN, 1, theme.tile_outline, None,
    )

    code = room_code or "—"
    canvas.text(
        LOBBY_MARGIN, layout.code_y + 6,
        f"房间码：{code}", theme.text, size=17,
    )
    cx, cy, cw, ch = layout.copy_rect
    canvas.rect(cx, cy, cw, ch, theme.button, theme.tile_outline)
    canvas.text(
        _centered_text_x(layout.copy_rect, "复制", 14), cy + 9,
        "复制", theme.text, size=14,
    )

    if your_seat is not None and your_seat != HOST_SEAT:
        prepare_rect = layout.prepare_rect
        canvas.rect(*prepare_rect, theme.button, theme.tile_outline)
        canvas.text(
            _centered_text_x(prepare_rect, "准备 / 取消", 16),
            prepare_rect[1] + (prepare_rect[3] - 16) // 2,
            "准备 / 取消", theme.text, size=16,
        )
    if your_seat == HOST_SEAT:
        start_rect = layout.start_rect
        fill = theme.accent if lobby_can_start(lobby) else theme.muted
        canvas.rect(*start_rect, fill, theme.tile_outline)
        canvas.text(
            _centered_text_x(start_rect, "开始游戏", 16),
            start_rect[1] + (start_rect[3] - 16) // 2,
            "开始游戏", theme.on_accent, size=16,
        )
    if notice:
        canvas.text(
            LOBBY_MARGIN, layout.prepare_rect[1] + layout.prepare_rect[3] + 16,
            notice, theme.danger, size=14,
        )
    return layout


# ---- 角色创建界面（v1.4，spec 3.2 / 3.6）----

CREATE_WIDTH = 960
CREATE_HEIGHT = 680
CREATE_MARGIN = 40
# 左栏：六大属性，每行「名称 · 数值 · − · ＋」。
CREATE_ROW_TOP = 100
CREATE_ROW_HEIGHT = 40
CREATE_MINUS_X = 210
CREATE_VALUE_X = 252
CREATE_PLUS_X = 330
CREATE_STEP_W = 34
CREATE_STEP_H = 30
# 右栏：职业四选一（2×2）+ 派生值预览。
CREATE_ROLE_X = (520, 728)
CREATE_ROLE_TOP = 128
CREATE_ROLE_W = 196
CREATE_ROLE_H = 64
CREATE_ROLE_GAP = 12
CREATE_PREVIEW_RECT = (520, 292, 404, 96)
# 下半区：技能 / 法术勾选，一行一项，整行可点。
CREATE_LIST_TOP = 432
CREATE_LIST_ROW_H = 34
CREATE_LIST_ROW_H_ITEM = 26
CREATE_LIST_WIDTH = 400
CREATE_SKILL_X = 48
CREATE_SPELL_X = 528
CREATE_BOTTOM_TOP = 596
CREATE_BUTTON_W = 180
CREATE_BUTTON_H = 44


@dataclass(frozen=True)
class CreateLayout:
    """角色创建界面布局：属性 ±、职业、技能/法术勾选与底部按钮。"""

    width: int
    height: int
    rows: tuple
    role_rects: tuple
    skill_rows: tuple
    spell_rows: tuple
    preview_rect: tuple[int, int, int, int]
    back_rect: tuple[int, int, int, int]
    confirm_rect: tuple[int, int, int, int]
    points_y: int
    list_title_y: int
    notice_y: int


def make_create_layout(draft) -> CreateLayout:
    """角色创建界面布局；技能/法术行数随职业可用列表变化（渲染与点击共用）。"""
    rows = tuple(
        (
            attribute,
            (
                CREATE_MINUS_X,
                CREATE_ROW_TOP + index * CREATE_ROW_HEIGHT + 4,
                CREATE_STEP_W,
                CREATE_STEP_H,
            ),
            (
                CREATE_PLUS_X,
                CREATE_ROW_TOP + index * CREATE_ROW_HEIGHT + 4,
                CREATE_STEP_W,
                CREATE_STEP_H,
            ),
        )
        for index, attribute in enumerate(config.ATTRIBUTES)
    )
    role_rects = tuple(
        (
            role,
            (
                CREATE_ROLE_X[index % 2],
                CREATE_ROLE_TOP + (index // 2) * (CREATE_ROLE_H + CREATE_ROLE_GAP),
                CREATE_ROLE_W,
                CREATE_ROLE_H,
            ),
        )
        for index, role in enumerate(config.ROLES)
    )
    skill_rows = _ability_rows(draft.available_skills(), CREATE_SKILL_X)
    spell_rows = _ability_rows(draft.available_spells(), CREATE_SPELL_X)
    return CreateLayout(
        width=CREATE_WIDTH,
        height=CREATE_HEIGHT,
        rows=rows,
        role_rects=role_rects,
        skill_rows=skill_rows,
        spell_rows=spell_rows,
        preview_rect=CREATE_PREVIEW_RECT,
        back_rect=(CREATE_MARGIN, CREATE_BOTTOM_TOP, CREATE_BUTTON_W, CREATE_BUTTON_H),
        confirm_rect=(
            CREATE_WIDTH - CREATE_MARGIN - CREATE_BUTTON_W,
            CREATE_BOTTOM_TOP,
            CREATE_BUTTON_W,
            CREATE_BUTTON_H,
        ),
        points_y=58,
        list_title_y=400,
        notice_y=CREATE_BOTTOM_TOP + CREATE_BUTTON_H + 12,
    )


def _ability_rows(entries, x):
    """技能/法术行：整行都是点击区（勾选框 + 名称 + 消耗）。"""
    return tuple(
        (
            entry,
            (x, CREATE_LIST_TOP + index * CREATE_LIST_ROW_H,
             CREATE_LIST_WIDTH, CREATE_LIST_ROW_H_ITEM),
        )
        for index, entry in enumerate(entries)
    )


def render_create(canvas, draft, *, layout=None, notice=None) -> CreateLayout:
    """渲染角色创建界面：属性分配、职业四选一、技能/法术勾选、派生值预览。"""
    theme = active_theme()
    layout = layout or make_create_layout(draft)
    canvas.clear(theme.background)
    canvas.text(CREATE_MARGIN, 20, "创建角色", theme.text, size=24)
    canvas.text(
        CREATE_MARGIN,
        layout.points_y,
        f"玩家名称：{draft.name or '未填写'}　"
        f"剩余点数：{draft.remaining}（共 {config.ATTRIBUTE_POOL}）",
        theme.muted if draft.remaining else theme.text,
        size=15,
    )

    # 六大属性：基础 5、± 步长 1、下限 5、上限 16。
    canvas.text(CREATE_MARGIN, CREATE_ROW_TOP - 24, "六大属性（点击 ± 分配）",
                theme.text, size=16)
    for attribute, minus_rect, plus_rect in layout.rows:
        row_y = minus_rect[1] - 4
        canvas.text(CREATE_MARGIN, row_y + 9, attribute, theme.text, size=16)
        canvas.text(
            CREATE_VALUE_X, row_y + 9,
            str(draft.attributes[attribute]), theme.text, size=16,
        )
        for rect, label in ((minus_rect, "−"), (plus_rect, "＋")):
            canvas.rect(rect[0], rect[1], rect[2], rect[3],
                        theme.button, theme.tile_outline)
            canvas.text(rect[0] + 12, rect[1] + 4, label, theme.text, size=16)

    # 职业四选一：选中青色描边高亮，各显示 HP/体力/魔力加值。
    canvas.text(CREATE_ROLE_X[0], CREATE_ROLE_TOP - 28, "职业（四选一）",
                theme.text, size=16)
    for role, rect in layout.role_rects:
        selected = role == draft.role
        canvas.rect(
            rect[0], rect[1], rect[2], rect[3],
            theme.selected if selected else theme.button,
            theme.card_outline if selected else theme.tile_outline,
        )
        template = config.ROLES[role]
        canvas.text(rect[0] + 14, rect[1] + 10, role, theme.text, size=18)
        canvas.text(
            rect[0] + 14, rect[1] + 36,
            f"HP {template['hp_bonus']:+d}  "
            f"体力 {template['stamina_bonus']:+d}  "
            f"魔力 {template['mana_bonus']:+d}",
            theme.muted,
            size=12,
        )

    # 派生值实时预览。
    preview = draft.preview()
    px, py, pw, ph = layout.preview_rect
    canvas.rect(px, py, pw, ph, theme.panel_bg, theme.tile_outline)
    canvas.text(px + 12, py + 8, "派生值预览", theme.muted, size=14)
    canvas.text(
        px + 12, py + 30,
        f"HP {preview['hp']}   AC {preview['ac']}   移动 {preview['move']}",
        theme.text, size=14,
    )
    canvas.text(
        px + 12, py + 52,
        f"命中 {preview['hit']}   伤害 {preview['damage']}",
        theme.text, size=14,
    )
    canvas.text(
        px + 12, py + 72,
        f"体力 {preview['stamina']}   魔力 {preview['mana']}",
        theme.text, size=14,
    )

    # 技能 / 法术：只列本职业可用项，无槽位数量限制。
    canvas.text(CREATE_SKILL_X - 8, layout.list_title_y,
                "技能（点击勾选，体力消耗）", theme.text, size=16)
    canvas.text(CREATE_SPELL_X - 8, layout.list_title_y,
                "法术（点击勾选，魔力消耗）", theme.text, size=16)
    for entry, rect in layout.skill_rows:
        _draw_ability_row(canvas, entry, rect, entry["id"] in draft.skills, "体力")
    for entry, rect in layout.spell_rows:
        _draw_ability_row(canvas, entry, rect, entry["id"] in draft.spells, "魔力")

    bx, by, bw, bh = layout.back_rect
    canvas.rect(bx, by, bw, bh, theme.button, theme.tile_outline)
    canvas.text(bx + 64, by + 12, "返回", theme.text, size=16)
    cx, cy, cw, ch = layout.confirm_rect
    canvas.rect(
        cx, cy, cw, ch,
        theme.muted if draft.remaining else theme.accent,
        theme.tile_outline,
    )
    canvas.text(cx + 44, cy + 12, "确认创建", theme.on_accent, size=16)

    text = notice or draft.error
    if text:
        canvas.text(CREATE_MARGIN, layout.notice_y, text, theme.danger, size=14)
    return layout


def _draw_ability_row(canvas, entry, rect, checked, cost_label):
    theme = active_theme()
    canvas.rect(
        rect[0] + 4, rect[1] + 2, 18, 18,
        theme.selected if checked else theme.panel_bg,
        theme.accent if checked else theme.tile_outline,
    )
    if checked:
        # 勾选标记用实心小方块：字体没有 ✓ 字形时不会变成方框乱码。
        canvas.rect(rect[0] + 8, rect[1] + 6, 10, 10, theme.accent, None)
    canvas.text(
        rect[0] + 30, rect[1] + 2,
        f"{entry['name']}（{cost_label} {entry['cost']}）",
        theme.text,
        size=14,
    )


# ---- 事件弹窗（v1.4 两段式，spec 3.2 / 3.4）----

POPUP_CARD_WIDTH = 640
POPUP_CARD_HEIGHT = 560
POPUP_PAD = 24
POPUP_IMAGE_HEIGHT = 200      # 图片区 592×200（约 3:1），与插图素材同比例不拉伸
POPUP_ROW_HEIGHT = 34
POPUP_BUTTON_W = 200
POPUP_BUTTON_H = 44


@dataclass(frozen=True)
class PopupLayout:
    """事件弹窗布局：叠在对局画面正中的模态卡片（图片区 → 标题 → 内容 → 按钮）。"""

    width: int
    height: int
    card_rect: tuple[int, int, int, int]
    image_rect: tuple[int, int, int, int]
    title_y: int
    body_y: int
    table_title_y: int
    branch_rows: tuple
    button_rect: tuple[int, int, int, int]
    notice_y: int


def make_popup_layout(popup, *, width=None, height=None) -> PopupLayout:
    """事件弹窗布局：居中的模态卡片；描述态排四行结果表，结果态不占表行。

    ``width`` / ``height`` 是底层对局窗口尺寸（由调用方传入），弹窗只占其中
    一块卡片区域，不做全屏页面。
    """
    width = width or POPUP_CARD_WIDTH + 2 * POPUP_PAD
    height = height or POPUP_CARD_HEIGHT + 2 * POPUP_PAD
    card_w = min(POPUP_CARD_WIDTH, max(360, width - 2 * POPUP_PAD))
    card_h = min(POPUP_CARD_HEIGHT, max(380, height - 2 * POPUP_PAD))
    card_x = (width - card_w) // 2
    card_y = (height - card_h) // 2
    content_x = card_x + POPUP_PAD
    content_w = card_w - 2 * POPUP_PAD
    image_rect = (content_x, card_y + POPUP_PAD, content_w, POPUP_IMAGE_HEIGHT)
    title_y = image_rect[1] + POPUP_IMAGE_HEIGHT + 16
    body_y = title_y + 34
    table_title_y = body_y + 26
    table_top = body_y + 52
    rows = ()
    if popup.get("state") == ui_popup.POPUP_PROMPT:
        rows = tuple(
            (
                branch.get("label", ""),
                branch.get("text", ""),
                (
                    content_x,
                    table_top + index * POPUP_ROW_HEIGHT,
                    content_w,
                    POPUP_ROW_HEIGHT - 6,
                ),
            )
            for index, branch in enumerate(popup.get("branches") or [])
        )
    button_y = card_y + card_h - POPUP_PAD - POPUP_BUTTON_H
    return PopupLayout(
        width=width,
        height=height,
        card_rect=(card_x, card_y, card_w, card_h),
        image_rect=image_rect,
        title_y=title_y,
        body_y=body_y,
        table_title_y=table_title_y,
        branch_rows=rows,
        button_rect=(
            card_x + (card_w - POPUP_BUTTON_W) // 2,
            button_y,
            POPUP_BUTTON_W,
            POPUP_BUTTON_H,
        ),
        notice_y=button_y - 24,
    )


def render_popup(canvas, popup, *, layout=None, your_seat=None, notice=None):
    """把事件弹窗画成对局画面上的模态卡片（不清屏、不占全屏）。"""
    theme = active_theme()
    layout = layout or make_popup_layout(popup)
    cx, cy, cw, ch = layout.card_rect
    canvas.rect(cx, cy, cw, ch, theme.panel_bg, theme.card_outline)
    content_x = cx + POPUP_PAD
    content_w = cw - 2 * POPUP_PAD

    # 图片区：事件插画位；没配图（或图片加载失败）时退回面板底占位，
    # 保持 spec 的自上而下顺序不变。
    ix, iy, iw, ih = layout.image_rect
    canvas.rect(ix, iy, iw, ih, theme.background, theme.tile_outline)
    cover = event_image_path(popup.get("event_id"))
    drawn = (
        canvas.image(ix, iy, cover, width=iw, height=ih) if cover else False
    )
    if not drawn:
        canvas.text(ix + 16, iy + 12, "事件插图", theme.muted, size=14)
    canvas.text(
        content_x, layout.title_y,
        popup.get("title") or "事件", theme.text, size=22,
    )

    if popup.get("state") == ui_popup.POPUP_PROMPT:
        canvas.text(
            content_x, layout.body_y,
            popup.get("description", ""), theme.muted, size=15,
        )
        canvas.text(
            content_x, layout.table_title_y,
            "骰点结果（大成功 / 成功 / 失败 / 大失败）", theme.text, size=15,
        )
        for label, text, rect in layout.branch_rows:
            canvas.rect(rect[0], rect[1], rect[2], rect[3],
                        theme.background, theme.tile_outline)
            canvas.text(rect[0] + 12, rect[1] + 4, label, theme.text, size=14)
            canvas.text(rect[0] + 96, rect[1] + 4, text, theme.muted, size=14)
    else:
        y = layout.body_y
        roll = ui_popup.roll_text(popup)
        if roll:
            canvas.text(content_x, y, roll, theme.text, size=28)
            y += 46
        label = popup.get("outcome_label") or ""
        if label:
            color = theme.accent if popup.get("success") else theme.danger
            canvas.text(content_x, y, label, color, size=20)
            y += 32
        text = popup.get("text", "")
        if text:
            canvas.text(content_x, y, text, theme.muted, size=15)

    # 底部按钮：描述态只有触发者可点（其余人只可查看），结果态所有人可点。
    if popup.get("state") == ui_popup.POPUP_PROMPT:
        clickable = ui_popup.can_confirm(popup, your_seat)
        label = "确定（掷骰）"
    else:
        clickable = ui_popup.can_ack(popup)
        label = "确定"
    bx, by, bw, bh = layout.button_rect
    canvas.rect(
        bx, by, bw, bh,
        theme.accent if clickable else theme.muted,
        theme.tile_outline,
    )
    canvas.text(
        _centered_text_x(layout.button_rect, label, 16), by + 12,
        label, theme.on_accent, size=16,
    )

    if notice:
        canvas.text(content_x, layout.notice_y, notice, theme.danger, size=14)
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

    def rect_alpha(self, x, y, w, h, color, alpha):
        """半透明矩形（alpha 0–255）：竖卡信息带这类需要透出底图的地方用。"""
        pygame = self._pygame
        layer = pygame.Surface((max(1, w), max(1, h)), pygame.SRCALPHA)
        layer.fill((color[0], color[1], color[2], int(alpha)))
        self.screen.blit(layer, (x, y))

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
                    if sur.get_size() == target:
                        scaled = sur
                    else:
                        # 缩小用平滑缩放：2x 立绘降到卡片尺寸时边缘不出锯齿。
                        scaled = pygame.transform.smoothscale(sur, target)
                    self._images[cache_key] = scaled
                except Exception:
                    self._images[cache_key] = None
        sur = self._images[cache_key]
        if sur is None:
            return False
        self.screen.blit(sur, (x, y))
        return True

    def image_cover(self, x, y, path, width, height):
        """铺满并居中裁切地画一张图（整窗背景用，不拉伸变形）。

        先把图按「较大缩放比」等比放大到能盖住目标框，再裁掉超出的边。
        找不到文件返回 False，调用方保留纯色底。
        """
        import os
        pygame = self._pygame
        if not path or not os.path.isfile(path):
            return False
        if not hasattr(self, "_covers"):
            self._covers = {}
        cache_key = (path, width, height)
        if cache_key not in self._covers:
            try:
                source = pygame.image.load(path)
                source_w, source_h = source.get_size()
                scale = max(width / source_w, height / source_h)
                target = (
                    max(width, int(source_w * scale + 0.5)),
                    max(height, int(source_h * scale + 0.5)),
                )
                scaled = pygame.transform.smoothscale(source, target)
                left = (target[0] - width) // 2
                top = (target[1] - height) // 2
                self._covers[cache_key] = scaled.subsurface(
                    (left, top, width, height)
                ).copy()
            except Exception:
                self._covers[cache_key] = None
        sur = self._covers[cache_key]
        if sur is None:
            return False
        self.screen.blit(sur, (x, y))
        return True
