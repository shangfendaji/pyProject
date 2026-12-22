"""渲染模块测试（ticket #29/#31/#32）：画布无关的纯渲染入口。"""

import os
import subprocess
import sys
from pathlib import Path

from game import board, config, session
from game.board import load_map
from game.main import build_local_session
from game.ui import render
from game.ui import input as input_module


def make_enemy(index, name="杂兵", pos=(1, 0), enemy_range=1, hp=8, max_hp=8, boss=False, down=False):
    return {
        "index": index,
        "name": name,
        "hp": hp,
        "max_hp": max_hp,
        "boss": boss,
        "down": down,
        "pos": list(pos) if pos is not None else None,
        "range": enemy_range,
        "move_points": 3,
    }


def make_player(seat, name, pos=(0, 0), hp=24, max_hp=24, move_points=3, downed=False, player_range=1, evacuated=False):
    return {
        "seat": seat,
        "name": name,
        "pos": list(pos) if pos is not None else None,
        "hp": hp,
        "max_hp": max_hp,
        "move_points": move_points,
        "downed": downed,
        "range": player_range,
        "evacuated": evacuated,
    }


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


def test_long_log_lines_are_wrapped_inside_panel():
    """日志带技能名与掷骰明细，必须折行留在面板内（曾整行溢出窗口）。"""
    chapter_map = load_map("chapter1")
    canvas = RecordingCanvas()
    long_line = (
        "玩家1 使用技能 强力打击 攻击 射手：d20=7 + 力量调整 +3 = 10，未命中 AC 11。"
    )
    layout = render.render(canvas, make_view(log=[long_line]), chapter_map)

    log_texts = [entry for entry in canvas.texts if entry[2] >= layout.log_y]
    assert log_texts
    for text, _x, _y, size in log_texts:
        assert render._approx_text_width(text, size) <= layout.panel_width


def test_enemy_row_shows_avatar_and_basic_stats():
    """敌人面板对齐玩家卡：名字、HP、AC、命中、伤害都要显示（不显示移动力）。"""
    chapter_map = load_map("chapter1")
    canvas = RecordingCanvas()
    view = make_view(
        phase=session.PHASE_COMBAT,
        enemies=[
            {
                "index": 0,
                "name": "射手",
                "hp": 6,
                "max_hp": 6,
                "boss": False,
                "down": False,
            }
        ],
    )

    render.render(canvas, view, chapter_map)

    drawn = [entry[0] for entry in canvas.texts]
    assert any("[0] 射手" in text for text in drawn)
    assert any("HP 6/6" in text and "AC 11" in text for text in drawn)
    assert any("命中 +2" in text and "伤害 1d6" in text for text in drawn)
    assert not any("移动" in text for text in drawn if "HP 6/6" in text)
    # 头像占位：名字首字画在行内方块上
    assert "射" in drawn


def test_player_card_stats_stay_inside_card_and_clear_of_toggle():
    """折叠态数值行不能超出卡片，也不能被「▸ 属性」按钮压住。"""
    chapter_map = load_map("chapter1")
    canvas = RecordingCanvas()
    layout = render.render(canvas, make_view(), chapter_map)

    card_x, card_y, card_w, card_h = render.player_card_rect(0, layout)
    toggle_y = render.player_card_toggle_rect(0, layout)[1]
    assert toggle_y < card_y + 36          # 按钮在右上角，不压数值行
    for text, x, y, size in canvas.texts:
        if card_y + 36 <= y < card_y + card_h:
            assert x + render._approx_text_width(text, size) <= card_x + card_w


def test_toggle_hit_area_covers_whole_button():
    """「展开属性」热区要覆盖整个按钮，点边缘也能展开（不能只有字形能点）。"""
    chapter_map = load_map("chapter1")
    view = make_view()
    layout = render.layout_for_view(chapter_map, view, expanded=set())
    tx, ty, tw, th = render.player_card_toggle_rect(0, layout)
    expected = {"type": "ui", "action": "toggle_card", "seat": 1}

    for point in (
        (tx + 2, ty + 2),
        (tx + tw - 2, ty + th - 2),
        (tx + tw // 2, ty + th // 2),
    ):
        assert input_module.handle_click(
            point, view, chapter_map, layout=layout
        ) == expected


def test_expanded_card_draws_all_six_attributes():
    """点开后必须真的画出六大属性，且卡片变高（不能只剩折叠高度）。"""
    chapter_map = load_map("chapter1")
    player = dict(
        make_player(1, "玩家1"),
        attributes={
            "力量": 16, "敏捷": 12, "体质": 12,
            "智力": 5, "感知": 8, "魅力": 10,
        },
    )
    view = make_view(players=[player])
    layout = render.layout_for_view(chapter_map, view, expanded={1})
    canvas = RecordingCanvas()

    render.render(canvas, view, chapter_map, layout=layout, expanded={1})

    drawn = " | ".join(entry[0] for entry in canvas.texts)
    for cell in ("力量 16", "敏捷 12", "体质 12", "智力 5", "感知 8", "魅力 10"):
        assert cell in drawn
    assert render.player_card_rect(0, layout)[3] == render.PLAYER_CARD_EXPANDED_HEIGHT


def test_wrap_text_keeps_english_words_whole():
    """英文 id 尽量不在中间断开（power_strike 不能被拦腰劈开）。"""
    lines = render.wrap_text("玩家1 使用技能 power_strike 攻击 射手", 13, 120)
    assert lines
    assert any("power_strike" in line for line in lines)
    for line in lines:
        assert render._approx_text_width(line, 13) <= 120


def test_wrap_text_hard_splits_overlong_token():
    """无空格超长串仍要按宽度硬切，不能溢出。"""
    lines = render.wrap_text("power_strike_power_strike_power_strike", 13, 60)
    assert lines
    for line in lines:
        assert render._approx_text_width(line, 13) <= 60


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


def test_over_screen_marks_clear_and_next_chapter():
    chapter_map = load_map("chapter1")
    win = make_view(
        phase=session.PHASE_OVER,
        current_seat=None,
        outcome=session.OUTCOME_WIN,
    )
    win_canvas = RecordingCanvas()

    render.render(win_canvas, win, chapter_map)

    win_texts = " ".join(text for text, *_ in win_canvas.texts)
    assert "对局结束：胜利" in win_texts
    assert "通关" in win_texts

    next_win = make_view(
        phase=session.PHASE_OVER,
        current_seat=None,
        outcome=session.OUTCOME_WIN,
    )
    next_win["next_chapter"] = "chapter2"
    next_canvas = RecordingCanvas()

    render.render(next_canvas, next_win, chapter_map)

    next_texts = " ".join(text for text, *_ in next_canvas.texts)
    assert "即将进入下一章：chapter2" in next_texts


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


def test_load_font_falls_back_to_default_when_no_candidate(monkeypatch):
    import os as _os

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

    # 确保硬编码字体路径在该测试里也不存在
    monkeypatch.setattr(_os.path, "isfile", lambda p: False)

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
    first_player = render.player_card_rect(0, layout)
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


# ---- v1.1：敌人地图渲染 / 范围高亮 / 座位高亮 / 大厅（issue #47）----


def test_enemy_is_drawn_on_its_map_tile_by_name():
    chapter_map = load_map("chapter1")
    view = make_view(
        phase=session.PHASE_COMBAT,
        enemies=[make_enemy(0, "杂兵", pos=(4, 4))],
    )
    canvas = RecordingCanvas()

    layout = render.render(canvas, view, chapter_map)

    enemy_color = render.enemy_color(view["enemies"][0])
    tile_x = layout.map_x + 4 * layout.tile_size
    tile_y = layout.map_y + 4 * layout.tile_size
    assert any(
        rect[2] == layout.tile_size - 8 and rect[3] == layout.tile_size - 8
        for rect in canvas.rects
    )
    assert any(
        abs(rect[0] - tile_x) < layout.tile_size
        and abs(rect[1] - tile_y) < layout.tile_size
        and rect[4] == enemy_color
        for rect in canvas.rects
    )
    assert "杂兵" in [text for text, *_ in canvas.texts]


def test_melee_ranged_and_down_enemies_have_different_styles():
    chapter_map = load_map("chapter1")
    view = make_view(
        phase=session.PHASE_COMBAT,
        enemies=[
            make_enemy(0, "杂兵", pos=(2, 0), enemy_range=1),
            make_enemy(1, "射手", pos=(3, 0), enemy_range=3),
            make_enemy(2, "杂兵", pos=(4, 0), enemy_range=1, hp=0, down=True),
        ],
    )
    melee = view["enemies"][0]
    ranged = view["enemies"][1]
    down = view["enemies"][2]

    assert render.enemy_color(melee) != render.enemy_color(ranged)
    assert render.enemy_color(down) not in (
        render.enemy_color(melee),
        render.enemy_color(ranged),
    )
    canvas = RecordingCanvas()
    render.render(canvas, view, chapter_map)
    fills = [fill for _, _, _, _, fill, _ in canvas.rects]
    assert render.ENEMY_COLOR in fills
    assert render.ENEMY_RANGED_COLOR in fills
    assert render.ENEMY_DOWN_COLOR in fills


def _highlighted_tiles(canvas, layout):
    tiles = set()
    for x, y, w, h, fill, outline in canvas.rects:
        if fill == render.RANGE_HIGHLIGHT and w == layout.tile_size:
            tiles.add(
                (
                    round((x - layout.map_x) / layout.tile_size),
                    round((y - layout.map_y) / layout.tile_size),
                )
            )
    return tiles


def test_combat_highlight_matches_range_and_line_of_sight():
    chapter_map = load_map("chapter1")
    view = make_view(
        phase=session.PHASE_COMBAT,
        players=[make_player(1, "玩家1", pos=(0, 0), player_range=3)],
        enemies=[make_enemy(0, "射手", pos=(3, 0), enemy_range=3)],
    )
    canvas = RecordingCanvas()

    layout = render.render(canvas, view, chapter_map)

    expected = render.attack_tiles(view, chapter_map)
    assert _highlighted_tiles(canvas, layout) == expected
    # 射程在 3 以内、视线可达的 (3,0) 被高亮；被墙挡住或超射程的格子不在集合里。
    assert (1, 0) in expected and (4, 0) not in expected
    from game.combat import in_range_and_sight

    assert all(
        in_range_and_sight((0, 0), tile, 3, chapter_map.cells)
        for tile in expected
    )


def test_combat_highlight_excludes_tiles_behind_blocked_terrain():
    chapter_map = load_map("chapter1")
    # chapter1 在 (2,0)/(3,0) 有阻挡地形（"..##....#...." 的第 0 行）。
    assert chapter_map.cell_at(2, 0).terrain == config.TERRAIN_BLOCKED
    view = make_view(
        phase=session.PHASE_COMBAT,
        players=[make_player(1, "玩家1", pos=(0, 0), player_range=4)],
        enemies=[make_enemy(0, "杂兵", pos=(5, 0), enemy_range=1)],
    )
    canvas = RecordingCanvas()
    layout = render.render(canvas, view, chapter_map)

    assert (2, 0) not in _highlighted_tiles(canvas, layout)
    assert (5, 0) not in _highlighted_tiles(canvas, layout)


def test_explore_has_no_attack_highlight():
    chapter_map = load_map("chapter1")
    view = make_view(players=[make_player(1, "玩家1", pos=(0, 0), player_range=3)])
    canvas = RecordingCanvas()

    render.render(canvas, view, chapter_map)

    assert render.attack_tiles(view, chapter_map) == set()
    assert _highlighted_tiles(canvas, render.make_layout(chapter_map)) == set()


def test_your_seat_row_is_highlighted_and_others_are_not():
    chapter_map = load_map("chapter1")
    view = make_view(
        phase=session.PHASE_COMBAT,
        current_seat=1,
        players=[
            make_player(1, "玩家1", pos=(0, 0)),
            make_player(2, "玩家2", pos=(1, 0)),
        ],
        enemies=[make_enemy(0, "杂兵", pos=(5, 0))],
    )
    canvas = RecordingCanvas()
    layout = render.render(canvas, view, chapter_map, your_seat=2)

    row1 = render.player_card_rect(0, layout)
    row2 = render.player_card_rect(1, layout)
    fills = {}
    for x, y, w, h, fill, outline in canvas.rects:
        for seat, row in ((1, row1), (2, row2)):
            if (x, y, w, h) == row:
                fills[seat] = fill
    assert fills[2] == render.MY_SEAT_COLOR
    assert fills[1] != render.MY_SEAT_COLOR
    texts = " ".join(text for text, *_ in canvas.texts)
    assert "你的座位：seat 2" in texts


def test_your_seat_label_only_marks_that_seat():
    chapter_map = load_map("chapter1")
    view = make_view(
        phase=session.PHASE_COMBAT,
        players=[
            make_player(1, "玩家1", pos=(0, 0)),
            make_player(2, "玩家2", pos=(1, 0)),
        ],
        enemies=[make_enemy(0, "杂兵", pos=(5, 0))],
    )
    canvas = RecordingCanvas()

    render.render(canvas, view, chapter_map, your_seat=2)

    seat_labels = [t for t, *_ in canvas.texts if "★" in t]
    assert len(seat_labels) == 1
    assert "seat 2" in seat_labels[0]


def test_lobby_render_shows_seat_names_prepare_state_and_buttons():
    lobby = {
        "type": "lobby",
        "capacity": 3,
        "started": False,
        "can_start": False,
        "seats": [
            {"seat": 1, "occupied": True, "ready": True},
            {"seat": 2, "occupied": True, "ready": False},
            {"seat": 3, "occupied": False, "ready": False},
        ],
    }
    players = [
        {"seat": 1, "name": "玩家1"},
        {"seat": 2, "name": "玩家2"},
    ]
    canvas = RecordingCanvas()

    layout = render.render_lobby(canvas, lobby, players=players, your_seat=2)

    texts = " ".join(text for text, *_ in canvas.texts)
    assert "玩家1" in texts and "玩家2" in texts
    assert "已准备" in texts
    assert "未准备" in texts
    assert "坑位暂空" in texts and "＋" in texts
    # Host 才画开始按钮；非 Host 画准备/取消。
    assert "开始" not in texts
    assert "准备 / 取消" in texts
    # 竖卡里应出现「我的」标记（your_seat=2）。
    seat_card = render.lobby_card_rect(1, layout)
    assert any(
        (x, y, w, h) == seat_card for x, y, w, h, _fill, _outline in canvas.rects
    )


def test_lobby_card_prefers_name_from_lobby_snapshot_over_roster():
    """竖卡标题优先用 lobby.seats[].name，覆盖对局快照里的默认角色名。"""
    lobby = {
        "type": "lobby",
        "capacity": 2,
        "started": False,
        "can_start": False,
        "seats": [
            {"seat": 1, "occupied": True, "ready": True, "name": "张三"},
            {"seat": 2, "occupied": True, "ready": False, "name": None},
        ],
    }
    players = [{"seat": 1, "name": "玩家1"}]
    canvas = RecordingCanvas()

    render.render_lobby(canvas, lobby, players=players, your_seat=2)

    texts = " ".join(text for text, *_ in canvas.texts)
    assert "张三" in texts
    assert "玩家1" not in texts
    # 没报名称的 seat 退回默认名「玩家N」（服务器按同一个名字建角色）。
    assert "玩家2" in texts


def test_lobby_notice_is_drawn_below_buttons_without_overlap():
    lobby = {
        "type": "lobby",
        "capacity": 2,
        "started": False,
        "can_start": False,
        "seats": [
            {"seat": 1, "occupied": True, "ready": True},
            {"seat": 2, "occupied": True, "ready": False},
        ],
    }
    canvas = RecordingCanvas()

    layout = render.render_lobby(
        canvas, lobby, your_seat=1, notice="Host 提示：还有玩家未准备：seat 2"
    )

    notice_texts = [
        (y, text) for text, _x, y, _size in canvas.texts
        if "未准备" in text and text.startswith("Host 提示")
    ]
    assert notice_texts and notice_texts[0][1] == "Host 提示：还有玩家未准备：seat 2"
    notice_y = notice_texts[0][0]
    assert notice_y >= layout.prepare_rect[1] + layout.prepare_rect[3] + 8
    assert layout.height >= notice_y + 14


def test_lobby_host_sees_start_button_only_when_can_start():
    lobby = {
        "type": "lobby",
        "capacity": 2,
        "started": False,
        "can_start": True,
        "seats": [
            {"seat": 1, "occupied": True, "ready": True},
            {"seat": 2, "occupied": True, "ready": True},
        ],
    }
    canvas = RecordingCanvas()

    layout = render.render_lobby(canvas, lobby, your_seat=1)

    texts = " ".join(text for text, *_ in canvas.texts)
    assert "开始" in texts

    lobby["can_start"] = False
    canvas = RecordingCanvas()
    render.render_lobby(canvas, lobby, your_seat=1)
    assert "开始" in " ".join(text for text, *_ in canvas.texts)
    start_rect = layout.start_rect
    click = (start_rect[0] + 4, start_rect[1] + 4)
    from game.ui import input as input_module

    assert input_module.handle_lobby_click(
        click, lobby, layout=layout, your_seat=1
    ) is None


# ---- v1.3：撤离点与已撤离状态渲染 ----


def test_exit_point_tile_draws_exit_marker():
    chapter_map = load_map("chapter1")
    assert chapter_map.exit_points == [(12, 1)]
    view = make_view()
    canvas = RecordingCanvas()

    layout = render.render(canvas, view, chapter_map)

    exit_x, exit_y = chapter_map.exit_points[0]
    tile_x = layout.map_x + exit_x * layout.tile_size
    tile_y = layout.map_y + exit_y * layout.tile_size
    exit_texts = [
        (text, x, y)
        for text, x, y, _size in canvas.texts
        if text == "E"
    ]
    assert exit_texts
    assert any(
        tile_x <= x < tile_x + layout.tile_size
        and tile_y <= y < tile_y + layout.tile_size
        for _text, x, y in exit_texts
    )
    # 撤离点用醒目的绿色角标，而不是普通灰色标记。
    assert any(
        fill == render.EXIT_BADGE_COLOR
        and tile_x <= x < tile_x + layout.tile_size
        and tile_y <= y < tile_y + layout.tile_size
        for x, y, _w, _h, fill, _outline in canvas.rects
    )


def test_exit_marker_stays_visible_when_player_stands_on_exit_tile():
    chapter_map = load_map("chapter1")
    exit_x, exit_y = chapter_map.exit_points[0]
    view = make_view(players=[make_player(1, "玩家1", pos=(exit_x, exit_y))])
    canvas = RecordingCanvas()

    layout = render.render(canvas, view, chapter_map)

    texts = [text for text, _x, _y, _size in canvas.texts]
    # 角标在玩家之后绘制，玩家站在撤离点格上时也不会盖住 E。
    assert texts.index("E") > texts.index("玩家1")
    tile_x = layout.map_x + exit_x * layout.tile_size
    tile_y = layout.map_y + exit_y * layout.tile_size
    assert any(
        fill == render.EXIT_BADGE_COLOR
        and tile_x <= x < tile_x + layout.tile_size
        and tile_y <= y < tile_y + layout.tile_size
        for x, y, _w, _h, fill, _outline in canvas.rects
    )


def test_exit_tiles_include_marker_only_cells():
    """通过 exit_tiles 统一「render 画 E」与「按 e 撤离」的判定来源。"""
    from game.board import Cell, MARKER_EXIT

    chapter_map = load_map("chapter1")
    chapter_map.cells[(0, 0)] = Cell(markers=(MARKER_EXIT,))

    assert (0, 0) in render.exit_tiles(chapter_map)
    assert (12, 1) in render.exit_tiles(chapter_map)


def test_evacuated_player_is_not_drawn_on_map_but_shown_in_panel():
    chapter_map = load_map("chapter1")
    view = make_view(
        phase=session.PHASE_EXPLORE,
        players=[
            make_player(1, "玩家1", pos=(2, 2), evacuated=True),
            make_player(2, "玩家2", pos=(3, 3)),
        ],
    )
    canvas = RecordingCanvas()

    layout = render.render(canvas, view, chapter_map)

    # 已撤离玩家不在地图格上画出来（不画方块、不画名字）。
    tile_x = layout.map_x + 2 * layout.tile_size
    tile_y = layout.map_y + 2 * layout.tile_size
    assert not any(
        x == tile_x + 6 and y == tile_y + 6 and fill == render.PLAYER_COLOR
        for x, y, _w, _h, fill, _outline in canvas.rects
    )
    map_texts = [
        text for text, x, y, _size in canvas.texts
        if tile_x <= x < tile_x + layout.tile_size
        and tile_y <= y < tile_y + layout.tile_size
    ]
    assert "玩家1" not in map_texts

    # 队伍面板仍显示该玩家，并标注「已撤离」（不是「倒地」）。
    panel_texts = [
        text for text, x, _y, _size in canvas.texts
        if x >= layout.panel_x
    ]
    row = render.player_card_rect(0, layout)
    row_texts = [
        text for text, _x, y, _size in canvas.texts
        if row[1] <= y < row[1] + row[3]
    ]
    assert any("玩家1" in text for text in row_texts)
    assert any("已撤离" in text for text in row_texts)
    assert not any("倒地" in text for text in row_texts)
