"""界面配色主题（v1.4）：切换主题只改 ``THEMES`` / ``use_theme`` 一处。

render（对局 / 大厅 / 提示）与 menu（主菜单）都从 ``active_theme()`` 取色，
所以一次切换会让整个界面一起变色。旧模块级常量仍保留在 ``render`` 里，
作为默认主题的别名，兼容既有测试与外部引用。
"""

from __future__ import annotations

from dataclasses import dataclass

from game import config


@dataclass(frozen=True)
class Theme:
    """一套界面颜色；字段按「用途」命名，不绑定具体界面。"""

    name: str
    background: tuple
    tile_colors: dict
    tile_outline: tuple
    text: tuple
    muted: tuple
    accent: tuple
    danger: tuple
    player: tuple
    button: tuple
    selected: tuple
    panel_bg: tuple
    enemy: tuple
    enemy_ranged: tuple
    enemy_down: tuple
    range_highlight: tuple
    my_seat: tuple
    other_seat: tuple
    exit_badge: tuple
    card_outline: tuple
    card_bg: tuple
    lobby_unready: tuple
    on_accent: tuple
    enemy_row: tuple
    enemy_row_down: tuple
    card_text_on_bg: tuple
    card_text_muted_on_bg: tuple
    host_badge_text: tuple
    end_overlay: tuple
    end_title: tuple


DEFAULT_THEME = Theme(
    name="default",
    background=(245, 240, 225),
    tile_colors={
        config.TERRAIN_PASSABLE: (232, 226, 205),
        config.TERRAIN_BLOCKED: (70, 70, 70),
        config.TERRAIN_DIFFICULT: (196, 168, 120),
    },
    tile_outline=(150, 140, 120),
    text=(30, 30, 30),
    muted=(110, 110, 110),
    accent=(17, 85, 204),
    danger=(170, 40, 40),
    player=(30, 110, 210),
    button=(200, 200, 190),
    selected=(205, 225, 250),
    panel_bg=(255, 255, 250),
    enemy=(180, 60, 50),
    enemy_ranged=(130, 70, 160),
    enemy_down=(150, 150, 150),
    range_highlight=(255, 215, 90),
    my_seat=(255, 251, 232),   # #fffbe8（v1.4 右侧信息卡：我的角色）
    other_seat=(238, 238, 238),
    exit_badge=(24, 128, 72),
    card_outline=(22, 214, 176),  # #16d6b0（当前回合描边 / Host 边框）
    card_bg=(246, 246, 240),
    lobby_unready=(12, 15, 16),
    on_accent=(255, 255, 255),
    enemy_row=(250, 235, 225),
    enemy_row_down=(235, 235, 235),
    card_text_on_bg=(255, 255, 255),
    card_text_muted_on_bg=(230, 236, 230),
    host_badge_text=(12, 15, 16),
    end_overlay=(40, 40, 40),
    end_title=(255, 220, 120),
)

DARK_THEME = Theme(
    name="dark",
    background=(28, 30, 34),
    tile_colors={
        config.TERRAIN_PASSABLE: (56, 58, 62),
        config.TERRAIN_BLOCKED: (18, 18, 20),
        config.TERRAIN_DIFFICULT: (96, 82, 58),
    },
    tile_outline=(96, 96, 100),
    text=(236, 236, 236),
    muted=(168, 168, 172),
    accent=(88, 168, 255),
    danger=(255, 128, 128),
    player=(70, 148, 232),
    button=(72, 74, 82),
    selected=(60, 80, 110),
    panel_bg=(38, 40, 46),
    enemy=(206, 86, 72),
    enemy_ranged=(168, 110, 210),
    enemy_down=(126, 126, 130),
    range_highlight=(150, 122, 44),
    my_seat=(72, 68, 40),
    other_seat=(58, 60, 66),
    exit_badge=(32, 156, 96),
    card_outline=(22, 214, 176),
    card_bg=(46, 48, 54),
    lobby_unready=(12, 15, 16),
    on_accent=(255, 255, 255),
    enemy_row=(58, 52, 48),
    enemy_row_down=(48, 50, 54),
    card_text_on_bg=(255, 255, 255),
    card_text_muted_on_bg=(230, 236, 230),
    host_badge_text=(12, 15, 16),
    end_overlay=(18, 18, 20),
    end_title=(255, 220, 120),
)

THEMES = {"default": DEFAULT_THEME, "dark": DARK_THEME}
_current_theme = DEFAULT_THEME


def active_theme() -> Theme:
    """当前正在使用的配色主题（绘制函数都从这里取色）。"""
    return _current_theme


def use_theme(name: str) -> Theme:
    """切换配色主题：只改这一处状态，整个界面的颜色随之变化。"""
    global _current_theme
    if name not in THEMES:
        raise ValueError(f"未知主题：{name}，可选：{sorted(THEMES)}")
    _current_theme = THEMES[name]
    return _current_theme
