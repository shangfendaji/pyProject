"""角色贴图 smoke test（一次性演示，不作为正式主循环的验证依据）。

只调用公开 API，不改 main.py：
  - board.load_map
  - main.build_local_session
  - character.PlayerCharacter (公开)
  - ui.render.layout_for_view / render / PygameCanvas (公开)
  - pygame.display / pygame.image / pygame.font

主循环是 `game.main.run_ui` 的简化副本（只画一帧静态快照），仅用于肉眼确认
四职业贴图效果；正式游戏的画面请用 `python -m game.main` 验证。

Windows GBK 友好：不打印非 ASCII 符号。

用法：python scripts/run_game_with_roles.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import pygame

from game import board as board_module
from game.character import PlayerCharacter
from game.main import build_local_session
from game.ui import render as ui_render

ASSETS = ROOT / "assets"
ROLE_IMG = {
    "战士": "char_warrior.png",
    "游侠": "char_ranger.png",
    "法师": "char_mage.png",
    "医师": "char_medic.png",
}


def _blit_role_images(screen, layout, players):
    """在 render() 的蓝方块之上贴奶蛙角色图。tile_size 从 layout 读，不硬编码。"""
    tile = layout.tile_size
    for char in players:
        img_path = ASSETS / ROLE_IMG.get(char.role, "char_warrior.png")
        if not img_path.exists():
            continue
        img = pygame.image.load(str(img_path)).convert_alpha()
        cx = layout.map_x + char.x * tile + (tile - img.get_width()) // 2
        cy = layout.map_y + char.y * tile + (tile - img.get_height()) // 2
        screen.blit(img, (cx, cy))


def main():
    chapter_map = board_module.load_map(
        "chapter1",
        maps_dir=ROOT / "data" / "maps",
        events_dir=ROOT / "data" / "events",
    )
    session = build_local_session(chapter="chapter1", player_count=4)
    # build_local_session 默认 4 玩家在 (0,0)(1,0)(2,0)(3,0) 一排；挪到 2x2
    for char, (x, y) in zip(session.players, [(0, 0), (1, 0), (0, 1), (1, 1)]):
        char.x, char.y = x, y
    view = session.snapshot()

    pygame.display.init()
    pygame.font.init()
    pygame.display.set_caption("pyProject 角色贴图 smoke test")

    layout = ui_render.layout_for_view(chapter_map, view)
    screen = pygame.display.set_mode((layout.width, layout.height))
    canvas = ui_render.PygameCanvas(screen)

    clock = pygame.time.Clock()
    while True:
        for event in pygame.event.get():
            if event.type == pygame.QUIT or (
                event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE
            ):
                pygame.quit()
                print("退出完成")
                return

        ui_render.render(canvas, view, chapter_map, layout=layout)
        _blit_role_images(screen, layout, session.players)
        pygame.display.flip()
        clock.tick(30)


if __name__ == "__main__":
    main()
