"""渲染模块测试（ticket #29/#31/#32）：画布无关的纯渲染入口。"""

import os
import subprocess
import sys
from pathlib import Path

from game import board, session
from game.board import load_map
from game.main import build_local_session
from game.ui import render


class RecordingCanvas:
    def __init__(self):
        self.calls = []
        self.rects = []
        self.texts = []

    def clear(self, color):
        self.calls.append(("clear", color))

    def rect(self, x, y, w, h, fill=None, outline=None):
        self.calls.append(("rect", x, y, w, h, fill, outline))
        self.rects.append((x, y, w, h, fill, outline))

    def text(self, x, y, text, color, *, size=16):
        self.calls.append(("text", x, y, text, color, size))
        self.texts.append((text, x, y, size))


def make_player(seat, name, pos=(0, 0), hp=24, max_hp=24, move_points=3, downed=False):
    return {
        "seat": seat,
        "name": name,
        "pos": list(pos),
        "hp": hp,
        "max_hp": max_hp,
        "move_points": move_points,
        "downed": downed,
    }


def make_view(
    phase=session.PHASE_EXPLORE,
    current_seat=1,
    players=None,
    enemies=None,
    log=None,
    outcome=None,
    chapter="chapter1",
):
    return {
        "type": "broadcast",
        "chapter": chapter,
        "phase": phase,
        "side": session.SIDE_PLAYERS,
        "current_seat": current_seat,
        "outcome": outcome,
        "players": players if players is not None else [make_player(1, "玩家1")],
        "enemies": enemies or [],
        "log": log or [],
    }


def test_make_layout_covers_map_and_panel():
    chapter_map = load_map("chapter1")
    layout = render.make_layout(chapter_map)

    assert layout.map_width == chapter_map.width * layout.tile_size
    assert layout.map_height == chapter_map.height * layout.tile_size
    assert layout.panel_x > layout.map_x + layout.map_width
    assert layout.width >= layout.panel_x + layout.panel_width
    assert layout.height >= layout.map_y + layout.map_height


def test_render_explore_draws_grid_and_status():
    chapter_map = load_map("chapter1")
    canvas = RecordingCanvas()
    view = make_view(log=["玩家1 移动到 (1, 0)"])

    layout = render.render(canvas, view, chapter_map)

    tiles = [
        rect
        for rect in canvas.rects
        if rect[2] == layout.tile_size and rect[3] == layout.tile_size
    ]
    assert len(tiles) >= chapter_map.width * chapter_map.height
    texts = " ".join(text for text, *_ in canvas.texts)
    assert session.PHASE_EXPLORE in texts
    assert "玩家1" in texts
    assert "移动力" in texts
    assert any(text == "?" for text, *_ in canvas.texts)
    assert "玩家1 移动到 (1, 0)" in texts


def test_render_combat_shows_enemies_and_outcome():
    chapter_map = load_map("chapter1")
    view = make_view(
        phase=session.PHASE_COMBAT,
        enemies=[
            {
                "index": 0,
                "name": "Boss",
                "hp": 20,
                "max_hp": 40,
                "boss": True,
                "down": False,
            },
            {
                "index": 1,
                "name": "杂兵",
                "hp": 0,
                "max_hp": 8,
                "boss": False,
                "down": True,
            },
        ],
        log=["Boss 行动"],
    )
    canvas = RecordingCanvas()

    render.render(canvas, view, chapter_map)

    texts = " ".join(text for text, *_ in canvas.texts)
    assert "Boss" in texts
    assert "HP 20/40" in texts
    assert "杂兵" in texts
    assert "倒地" in texts
    assert "Boss 行动" in texts

    over = make_view(
        phase=session.PHASE_OVER,
        current_seat=None,
        enemies=view["enemies"],
        log=["击败 Boss，战斗胜利"],
        outcome=session.OUTCOME_WIN,
    )
    over_canvas = RecordingCanvas()
    render.render(over_canvas, over, chapter_map)
    over_texts = " ".join(text for text, *_ in over_canvas.texts)
    assert "对局结束：胜利" in over_texts


def test_render_notice_shows_text_and_title():
    canvas = RecordingCanvas()

    render.render_notice(canvas, "连接断开：对端关闭", title="连接提示")

    texts = " ".join(text for text, *_ in canvas.texts)
    assert "连接断开：对端关闭" in texts
    assert "连接提示" in texts


def test_render_notice_uses_given_layout_origin():
    chapter_map = load_map("chapter1")
    layout = render.make_layout(chapter_map)
    canvas = RecordingCanvas()

    render.render_notice(canvas, "房间已满", layout=layout, title="提示")

    assert canvas.texts[0][1:] == (layout.map_x, layout.map_y, 22)
    assert canvas.texts[1][1:] == (layout.map_x, layout.map_y + 36, 16)


def test_load_font_picks_first_available_cjk_candidate():
    class FakeFont:
        def __init__(self, path, size):
            self.path = path
            self.size = size

    class FakePyFont:
        @staticmethod
        def match_font(name):
            return "C:/fonts/simhei.ttf" if name == "SimHei" else None

        @staticmethod
        def Font(path, size):
            return FakeFont(path, size)

    class FakePy:
        font = FakePyFont

    font = render.load_font(FakePy, 16)

    assert isinstance(font, FakeFont)
    assert font.path == "C:/fonts/simhei.ttf"
    assert font.size == 16


def test_load_font_falls_back_to_default_when_no_candidate():
    class FakeFont:
        def __init__(self, path, size):
            self.path = path
            self.size = size

    class FakePyFont:
        @staticmethod
        def match_font(name):
            return None

        @staticmethod
        def Font(path, size):
            return FakeFont(path, size)

    class FakePy:
        font = FakePyFont

    font = render.load_font(FakePy, 16)

    assert font.path is None
    assert font.size == 16


def test_enemy_row_rects_are_stacked_inside_panel():
    layout = render.make_layout(load_map("chapter1"))

    first = render.enemy_row_rect(0, layout)
    second = render.enemy_row_rect(1, layout)

    assert first[0] >= layout.panel_x
    assert first[2] == layout.panel_width
    assert second[1] == first[1] + layout.enemy_row_height


def test_render_welcome_snapshot_from_real_session():
    game_session = build_local_session("chapter1", 2)
    view = game_session.snapshot()
    chapter_map = load_map(view["chapter"])
    canvas = RecordingCanvas()

    render.render(canvas, view, chapter_map)

    texts = " ".join(text for text, *_ in canvas.texts)
    assert "玩家1" in texts
    assert "玩家2" in texts
    assert session.PHASE_EXPLORE in texts
    assert board.MARKER_SPAWN in chapter_map.cell_at(0, 0).markers


def test_render_same_tile_players_are_both_drawn():
    chapter_map = load_map("chapter1")
    view = make_view(
        players=[
            make_player(1, "玩家1", pos=(0, 0)),
            make_player(2, "玩家2", pos=(0, 0)),
        ]
    )
    canvas = RecordingCanvas()

    render.render(canvas, view, chapter_map)

    texts = [text for text, *_ in canvas.texts]
    assert "玩家1" in texts
    assert "玩家2" in texts


def test_layout_grows_with_more_enemies_than_reserved_slots():
    chapter_map = load_map("chapter1")
    enemies = [
        {
            "index": index,
            "name": "杂兵",
            "hp": 8,
            "max_hp": 8,
            "boss": False,
            "down": False,
        }
        for index in range(5)
    ]
    view = make_view(phase=session.PHASE_COMBAT, enemies=enemies)

    layout = render.layout_for_view(chapter_map, view)

    fifth = render.enemy_row_rect(4, layout)
    first_player = render.player_row_rect(0, layout)
    assert fifth[1] + fifth[3] <= first_player[1]
    over = render.render(RecordingCanvas(), view, chapter_map)
    assert over.player_rows_y > fifth[1] + fifth[3]


def test_ui_modules_import_without_pygame():
    root = Path(__file__).resolve().parents[1]
    env = dict(os.environ)
    env["PYTHONPATH"] = str(root / "src")
    code = (
        "import sys; import game.ui.render, game.ui.input, game.board; "
        "assert 'pygame' not in sys.modules"
    )
    subprocess.run([sys.executable, "-c", code], env=env, check=True)
