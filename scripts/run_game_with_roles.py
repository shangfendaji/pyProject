"""不碰任何队友代码，hook run_pygame 在 render 之后 blit 角色图。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import pygame

from game import main as main_mod
from game import board as board_module
from game.ui import render as ui_render

TILE_SIZE = 48
ASSETS = ROOT / "assets"

ROLE_IMG = {
    "战士": "char_warrior.png",
    "游侠": "char_ranger.png",
    "法师": "char_mage.png",
    "医师": "char_medic.png",
}


def blit_roles(screen, layout, players):
    for char in players:
        img_path = ASSETS / ROLE_IMG.get(char.role, "char_warrior.png")
        if not img_path.exists():
            continue
        img = pygame.image.load(str(img_path)).convert_alpha()
        px = layout.map_x + char.x * TILE_SIZE
        py = layout.map_y + char.y * TILE_SIZE
        iw, ih = img.get_size()
        bx = px + (TILE_SIZE - iw) // 2
        by = py + (TILE_SIZE - ih) // 2
        screen.blit(img, (bx, by))


def main():
    session = main_mod.build_local_session(chapter="chapter1", player_count=4)
    chapter_map = board_module.load_map(
        "chapter1",
        maps_dir=ROOT / "data" / "maps",
        events_dir=ROOT / "data" / "events",
    )
    controller = main_mod.LocalController(session, chapter_map)
    controller.view = session.snapshot()

    # 手动起 pygame（不走 run_pygame 内部函数，直接在循环里 hook）
    pygame = main_mod._load_pygame()
    pygame.display.init()
    pygame.font.init()
    pygame.display.set_caption(f"{main_mod.config.GAME_NAME} 角色贴图测试")

    layout = ui_render.layout_for_view(chapter_map, controller.view)
    screen = pygame.display.set_mode((layout.width, layout.height))
    canvas = ui_render.PygameCanvas(screen)

    clock = pygame.time.Clock()
    running = True

    while running:
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                running = False
            elif not main_mod._handle_event(
                pygame, controller, chapter_map, layout, event
            ):
                if event.type == pygame.KEYDOWN:
                    running = False

        controller.poll()
        view = controller.view
        layout = ui_render.layout_for_view(chapter_map, view)
        if screen.get_size() != (layout.width, layout.height):
            screen = pygame.display.set_mode((layout.width, layout.height))
            canvas = ui_render.PygameCanvas(screen)

        # 1) 正式 render（shangfendaji/Willow 写的）
        ui_render.render(canvas, view, chapter_map, layout=layout)

        # 2) 额外贴角色图（我的 hook，不改队友代码）
        blit_roles(screen, layout, session.players)

        # 3) 右下角提示
        canvas.text(
            layout.width - 260, layout.height - 22,
            "[角色贴图测试] ESC 退出", (17, 85, 204), size=12,
        )

        pygame.display.flip()
        clock.tick(30)

    pygame.quit()
    print("✅ 退出")


if __name__ == "__main__":
    main()
