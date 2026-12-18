"""pygame 渲染：地图、角色、敌人与 UI 绘制。

渲染入口只依赖状态机广播快照与地图数据，不读状态机；通过最小画布接口
（clear / rect / text）绘制，测试用记录画布即可，只有使用 ``PygameCanvas``
时才会 import pygame。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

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
ENEMY_COLOR = (180, 60, 50)
BUTTON_COLOR = (200, 200, 190)
PANEL_BG = (255, 255, 250)

# 面板里固定预留的名额，和布局的静态计算结果保持一致。
ENEMY_SLOTS = 4
PLAYER_SLOTS = 4
LOG_LINES = 6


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


def make_layout(chapter_map, *, tile_size=48, margin=16, panel_width=300) -> Layout:
    """按地图尺寸计算布局；渲染与输入共用同一份布局。"""
    # 顶部预留状态行（阶段 / 当前玩家 / 移动力），地图从它下面开始。
    header = 44
    map_x = margin
    map_y = margin + header
    map_width = chapter_map.width * tile_size
    map_height = chapter_map.height * tile_size
    panel_x = map_x + map_width + margin

    enemy_rows_y = margin + header
    player_rows_y = enemy_rows_y + ENEMY_SLOTS * 26 + 24
    button_y = player_rows_y + PLAYER_SLOTS * 24 + 12
    log_y = button_y + 32 + 16

    height = max(
        map_y + map_height + margin,
        log_y + LOG_LINES * 20 + 32 + margin,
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
        enemy_row_height=26,
        player_rows_y=player_rows_y,
        player_row_height=24,
        end_turn_rect=(panel_x, button_y, panel_width, 32),
        log_y=log_y,
    )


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
    player_by_pos = {}
    for player in view.get("players", []):
        pos = player.get("pos", [0, 0])
        player_by_pos[(pos[0], pos[1])] = player

    for (x, y), cell in chapter_map.cells.items():
        rx, ry, rw, rh = _tile_rect(x, y, layout)
        fill = TILE_COLORS.get(cell.terrain, TILE_COLORS[config.TERRAIN_PASSABLE])
        canvas.rect(rx, ry, rw, rh, fill, TILE_OUTLINE)
        if cell.event_id:
            canvas.text(rx + 13, ry + 11, "?", ACCENT, size=20)
        if board_module.MARKER_SPAWN in cell.markers:
            canvas.text(rx + 4, ry + rh - 18, "S", MUTED, size=12)
        if board_module.MARKER_EXIT in cell.markers:
            canvas.text(rx + 4, ry + rh - 18, "E", MUTED, size=12)
        player = player_by_pos.get((x, y))
        if player is not None:
            canvas.rect(
                rx + 6, ry + 6, rw - 12, rh - 12, PLAYER_COLOR, None
            )
            canvas.text(rx + 9, ry + 6, player.get("name", "?"), (255, 255, 255), size=12)


def _draw_status(canvas, view, layout: Layout):
    phase = view.get("phase", "")
    current_seat = view.get("current_seat")
    players = view.get("players", [])
    current = next(
        (player for player in players if player.get("seat") == current_seat), None
    )
    canvas.text(layout.map_x, layout.map_y - 44, f"阶段：{phase}", TEXT_COLOR, size=20)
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
            layout.log_y + offset * 20,
            str(entry),
            MUTED,
            size=13,
        )

    if view.get("phase") == session_module.PHASE_OVER:
        outcome = view.get("outcome")
        canvas.text(
            layout.panel_x,
            layout.log_y + LOG_LINES * 20 + 4,
            f"对局结束：{outcome}",
            DANGER,
            size=20,
        )


def render(canvas, view, chapter_map, *, layout=None) -> Layout:
    """把快照画到画布上；返回实际使用的布局（输入层可复用）。"""
    if layout is None:
        layout = make_layout(chapter_map)
    canvas.clear(BACKGROUND)
    _draw_status(canvas, view, layout)
    _draw_map(canvas, chapter_map, view, layout)
    _draw_panel(canvas, view, layout)
    return layout


def render_notice(canvas, text, *, layout=None, title=None):
    """在画布上画错误 / 断线提示（联机入口用）。"""
    width = layout.width if layout is not None else 480
    height = layout.height if layout is not None else 160
    canvas.clear(BACKGROUND)
    if title:
        canvas.text(24, 24, title, TEXT_COLOR, size=22)
    canvas.text(24, 60 if title else 24, text, DANGER, size=16)


class PygameCanvas:
    """最小画布接口的 pygame 适配器；构造时才 import pygame。"""

    def __init__(self, screen):
        import pygame

        self._pygame = pygame
        self.screen = screen
        self._fonts: dict[int, object] = {}

    def _get_font(self, size):
        pygame = self._pygame
        if size not in self._fonts:
            try:
                font = pygame.font.SysFont(
                    "Microsoft YaHei", size, bold=False
                )
            except Exception:
                font = pygame.font.Font(None, size)
            self._fonts[size] = font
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
