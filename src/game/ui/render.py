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
MARKER_SYMBOLS = {
    board_module.MARKER_SPAWN: "S",
    board_module.MARKER_EXIT: "E",
}

# 面板里固定预留的名额；实际渲染/点击按「至少这么多、按快照数量放大」计算。
ENEMY_SLOTS = 4
PLAYER_SLOTS = 4
ENEMY_ROW_HEIGHT = 26
PLAYER_ROW_HEIGHT = 24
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
    log_y = button_y + BUTTON_HEIGHT + 16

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


def _draw_map(canvas, chapter_map, view, layout: Layout):
    players_by_pos = {}
    for player in view.get("players", []):
        pos = player.get("pos", [0, 0])
        players_by_pos.setdefault((pos[0], pos[1]), []).append(player)

    for (x, y), cell in chapter_map.cells.items():
        rx, ry, rw, rh = _tile_rect(x, y, layout)
        fill = TILE_COLORS.get(cell.terrain, TILE_COLORS[config.TERRAIN_PASSABLE])
        canvas.rect(rx, ry, rw, rh, fill, TILE_OUTLINE)
        if cell.event_id:
            canvas.text(rx + 13, ry + 11, "?", ACCENT, size=20)
        for row, marker in enumerate(cell.markers):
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
            canvas.rect(
                rx + 6 + offset,
                ry + 6 + offset,
                rw - 12 - offset,
                rh - 12 - offset,
                PLAYER_COLOR,
                None,
            )
            canvas.text(
                rx + 9 + offset,
                ry + 6 + offset,
                player.get("name", "?"),
                (255, 255, 255),
                size=12,
            )


def _draw_status(canvas, view, layout: Layout):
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
        canvas.text(
            layout.map_x,
            layout.map_y - 22,
            f"当前玩家：{current.get('name', '')}（seat {current.get('seat')}） "
            f"移动力 {current.get('move_points', 0)}",
            TEXT_COLOR,
            size=16,
        )
    else:
        canvas.text(
            layout.map_x,
            layout.map_y - 22,
            "当前玩家：—",
            TEXT_COLOR,
            size=16,
        )


def _draw_panel(canvas, view, layout: Layout):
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
        fill = (225, 235, 250) if current else (250, 250, 250)
        canvas.rect(row_x, row_y, row_w, row_h, fill, TILE_OUTLINE)
        state = (
            "倒地" if player.get("downed") else f"HP {player.get('hp', 0)}/{player.get('max_hp', 0)}"
        )
        canvas.text(
            layout.panel_x + 6,
            row_y + 4,
            f"seat {player.get('seat')} {player.get('name', '')} {state}"
            f" 移动力 {player.get('move_points', 0)}",
            TEXT_COLOR,
            size=13,
        )

    bx, by, bw, bh = layout.end_turn_rect
    canvas.rect(bx, by, bw, bh, BUTTON_COLOR, TILE_OUTLINE)
    canvas.text(bx + 80, by + 8, "结束回合（Enter）", TEXT_COLOR, size=14)

    for offset, entry in enumerate(view.get("log", [])[-LOG_LINES:]):
        canvas.text(
            layout.panel_x,
            layout.log_y + offset * LOG_LINE_HEIGHT,
            str(entry),
            MUTED,
            size=13,
        )

    if view.get("phase") == session_module.PHASE_OVER:
        outcome = view.get("outcome")
        canvas.text(
            layout.panel_x,
            layout.log_y + LOG_LINES * LOG_LINE_HEIGHT + 4,
            f"对局结束：{outcome}",
            DANGER,
            size=20,
        )


def render(canvas, view, chapter_map, *, layout=None) -> Layout:
    """把快照画到画布上；返回实际使用的布局（输入层可复用）。"""
    if layout is None:
        layout = layout_for_view(chapter_map, view)
    canvas.clear(BACKGROUND)
    _draw_status(canvas, view, layout)
    _draw_map(canvas, chapter_map, view, layout)
    _draw_panel(canvas, view, layout)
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


def load_font(pygame, size):
    """按候选列表找第一个可用的中文字体；找不到才退回 pygame 默认字体。"""
    for name in FONT_CANDIDATES:
        try:
            path = pygame.font.match_font(name)
        except Exception:
            path = None
        if path:
            return pygame.font.Font(path, size)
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
