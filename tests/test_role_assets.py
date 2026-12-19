"""角色贴图脚本冒烟测试（PR #44 review 跟进）。

用 dummy SDL 驱动跑通 `scripts/run_game_with_roles.py` 的公开 API 链路：
四张职业图存在、能在真实布局上贴图且不崩；不需要显示器或网络。
"""

import importlib.util
from pathlib import Path

import pytest

from game import board
from game.main import build_local_session
from game.ui import render as ui_render

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "run_game_with_roles.py"


@pytest.fixture(autouse=True)
def dummy_video(monkeypatch):
    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")


def load_script():
    """按文件路径加载脚本模块（scripts/ 不是包，避免污染 sys.path）。"""
    pytest.importorskip("pygame")
    spec = importlib.util.spec_from_file_location("run_game_with_roles", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_role_assets_exist_for_every_role():
    module = load_script()

    assert set(module.ROLE_IMG) == {"战士", "游侠", "法师", "医师"}
    for role, name in module.ROLE_IMG.items():
        path = module.ASSETS / name
        assert path.exists(), f"缺少 {role} 的贴图：{path}"
        assert path.stat().st_size > 0


def test_blit_role_images_runs_on_real_layout():
    module = load_script()
    pygame = pytest.importorskip("pygame")
    chapter_map = board.load_map("chapter1")
    session = build_local_session("chapter1", 4)
    view = session.snapshot()
    layout = ui_render.layout_for_view(chapter_map, view)

    pygame.display.init()
    pygame.font.init()
    try:
        screen = pygame.display.set_mode((layout.width, layout.height))
        canvas = ui_render.PygameCanvas(screen)
        ui_render.render(canvas, view, chapter_map, layout=layout)
        module._blit_role_images(screen, layout, session.players)
    finally:
        pygame.quit()
