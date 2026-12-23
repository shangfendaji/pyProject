"""v1.4 UI 第一阶段测试（issue #78）：右侧信息卡 / 等待房间 / 配色枚举。

纯记录画布 + 手写快照：不需要 pygame、显示器或网络。
"""

import pytest

from pathlib import Path

from game import config
from game import session
from game.board import load_map
from game.main import build_local_session
from game.ui import input as input_module
from game.ui import render
from game.ui import theme as theme_module


class RecordingCanvas:
    def __init__(self):
        self.rects = []
        self.texts = []
        self.text_colors = []
        self.images = []
        self.cleared = []

    def clear(self, color):
        self.cleared.append(color)

    def rect(self, x, y, w, h, fill=None, outline=None):
        self.rects.append((x, y, w, h, fill, outline))

    def text(self, x, y, text, color, *, size=16):
        self.texts.append((text, x, y, size))
        self.text_colors.append(color)

    def image(self, x, y, path, *, size=48, width=None, height=None):
        self.images.append((x, y, path, size, width, height))
        return True


def make_player(seat, name="玩家", pos=(0, 0), role="战士", **extra):
    player = {
        "seat": seat,
        "name": name,
        "role": role,
        "pos": list(pos) if pos is not None else None,
        "hp": 24,
        "max_hp": 24,
        "move_points": 3,
        "downed": False,
        "evacuated": False,
        "range": 1,
    }
    player.update(extra)
    return player


def make_view(players=None, **extra):
    view = {
        "type": "broadcast",
        "chapter": "chapter1",
        "phase": session.PHASE_EXPLORE,
        "side": session.SIDE_PLAYERS,
        "current_seat": 1,
        "outcome": None,
        "players": players if players is not None else [make_player(1)],
        "enemies": [],
        "log": [],
    }
    view.update(extra)
    return view


def make_lobby(capacity=4, ready=(1,), occupied=(1, 2, 3, 4)):
    return {
        "type": "lobby",
        "capacity": capacity,
        "started": False,
        "can_start": False,
        "seats": [
            {"seat": seat, "occupied": seat in occupied, "ready": seat in ready}
            for seat in range(1, capacity + 1)
        ],
    }


# ---- 右侧信息卡 ----


def test_player_card_collapsed_shows_combat_stats_only():
    chapter_map = load_map("chapter1")
    player = make_player(
        1,
        "玩家1",
        attributes={"力量": 16, "敏捷": 12, "体质": 12, "智力": 5, "感知": 8, "魅力": 10},
    )
    canvas = RecordingCanvas()

    layout = render.render(canvas, make_view(players=[player]), chapter_map)

    texts = " ".join(text for text, *_ in canvas.texts)
    assert "HP" in texts and "AC" in texts and "移动" in texts
    assert "命中" in texts and "伤害" in texts and "体力" in texts and "魔力" in texts
    # 收起态不展开六大属性。
    assert "力量" not in texts
    assert "展开属性" in texts
    assert layout.player_cards[0][3] == render.PLAYER_CARD_HEIGHT


def test_player_card_expanded_shows_six_attributes():
    chapter_map = load_map("chapter1")
    player = make_player(
        1,
        "玩家1",
        attributes={"力量": 16, "敏捷": 12, "体质": 12, "智力": 5, "感知": 8, "魅力": 10},
    )
    view = make_view(players=[player])
    canvas = RecordingCanvas()

    layout = render.render(canvas, view, chapter_map, expanded={1})

    texts = " ".join(text for text, *_ in canvas.texts)
    for attribute in ("力量", "敏捷", "体质", "智力", "感知", "魅力"):
        assert f"{attribute} " in texts
    assert "收起属性" in texts
    assert layout.player_cards[0][3] == render.PLAYER_CARD_EXPANDED_HEIGHT


def test_player_card_without_v14_fields_degrades_gracefully():
    """#74 未合入前快照没有属性/AC/体力/魔力：卡片不能崩，也不能显示 None。"""
    chapter_map = load_map("chapter1")
    canvas = RecordingCanvas()

    layout = render.render(canvas, make_view(players=[make_player(1, "玩家1")]), chapter_map)

    texts = " ".join(text for text, *_ in canvas.texts)
    assert "None" not in texts
    assert "—" in texts
    assert layout.width > 0


def test_current_turn_card_gets_cyan_outline_and_my_card_gets_light_fill():
    chapter_map = load_map("chapter1")
    view = make_view(
        players=[make_player(1, "玩家1"), make_player(2, "玩家2")],
        current_seat=1,
    )
    canvas = RecordingCanvas()

    layout = render.render(canvas, view, chapter_map, your_seat=2)

    cards = [render.player_card_rect(index, layout) for index in range(2)]
    fills = {r[:4]: r[4] for r in canvas.rects}
    outlines = {r[:4]: r[5] for r in canvas.rects}
    assert fills[cards[1]] == theme_module.DEFAULT_THEME.my_seat
    assert fills[cards[0]] == theme_module.DEFAULT_THEME.other_seat
    assert outlines[cards[0]] == theme_module.DEFAULT_THEME.card_outline
    assert outlines[cards[1]] != theme_module.DEFAULT_THEME.card_outline


def test_card_click_toggles_attributes_and_body_click_heals():
    chapter_map = load_map("chapter1")
    view = make_view(
        players=[make_player(1, "玩家1"), make_player(2, "玩家2")],
        current_seat=1,
    )
    layout = render.make_layout(chapter_map)
    toggle = render.player_card_toggle_rect(1, layout)
    click = (toggle[0] + toggle[2] // 2, toggle[1] + toggle[3] // 2)

    assert input_module.handle_click(click, view, chapter_map, layout=layout) == {
        "type": "ui",
        "action": "toggle_card",
        "seat": 2,
    }
    # 非当前回合玩家也能展开属性（只是不能治疗/复活）。
    assert input_module.handle_click(
        click, view, chapter_map, layout=layout, your_seat=2
    ) == {"type": "ui", "action": "toggle_card", "seat": 2}
    # 卡片非属性区域 → 治疗队友。
    card = render.player_card_rect(1, layout)
    assert input_module.handle_click(
        (card[0] + 100, card[1] + 10), view, chapter_map, layout=layout
    ) == {"type": "action", "action": "heal", "target": 2}


def test_expanded_card_layout_is_taller_than_collapsed():
    chapter_map = load_map("chapter1")
    view = make_view(players=[make_player(1), make_player(2)])
    collapsed = render.layout_for_view(chapter_map, view)
    expanded = render.layout_for_view(chapter_map, view, expanded={1})
    assert expanded.height > collapsed.height
    assert expanded.player_cards[1][1] > collapsed.player_cards[1][1]


def test_avatar_is_56_and_collapsed_card_is_60_to_70_high():
    chapter_map = load_map("chapter1")
    assert 60 <= render.PLAYER_CARD_HEIGHT <= 70
    canvas = RecordingCanvas()

    layout = render.render(canvas, make_view(players=[make_player(1)]), chapter_map)

    assert layout.player_cards[0][3] == render.PLAYER_CARD_HEIGHT
    # 头像贴图 56×56（记录画布记下 image 调用）。
    assert any(size == 56 for _x, _y, _path, size, _w, _h in canvas.images)


def test_hit_and_damage_use_weapon_totals_when_snapshot_has_them():
    """GLOSSARY「命中修正」「伤害」：命中=力量调整值+武器加成，伤害=伤害骰+力量调整值。"""
    stats = render.player_card_stats(
        {
            "hp": 24,
            "max_hp": 24,
            "ac": 16,
            "move": 3,
            "attack": 3,
            "strength": 3,
            "hit_bonus": 4,
            "damage_dice": "1d6",
        }
    )
    assert stats["hit"] == 4
    assert stats["damage"] == "1d6+3"

    # 旧快照只有 attack/strength 时退回原值，不报错。
    legacy = render.player_card_stats({"attack": 3, "strength": 3})
    assert legacy["hit"] == 3
    assert legacy["damage"] == 3


def test_ready_tag_comes_from_lobby_snapshot():
    chapter_map = load_map("chapter1")
    view = make_view(
        players=[make_player(1, "玩家1"), make_player(2, "玩家2")],
        lobby={
            "capacity": 2,
            "seats": [
                {"seat": 1, "occupied": True, "ready": True},
                {"seat": 2, "occupied": True, "ready": False},
            ],
        },
    )
    canvas = RecordingCanvas()

    render.render(canvas, view, chapter_map)

    texts = " ".join(text for text, *_ in canvas.texts)
    assert "已准备" in texts
    # 对局快照本身不带 ready 时也不会误标已准备。
    plain = RecordingCanvas()
    render.render(plain, make_view(players=[make_player(1)]), chapter_map)
    assert "已准备" not in " ".join(text for text, *_ in plain.texts)


# ---- 等待房间 ----


def test_lobby_vertical_card_states():
    lobby = make_lobby(capacity=4, ready=(1, 2), occupied=(1, 2, 3))
    players = [
        {"seat": 1, "name": "玩家1", "role": "战士"},
        {"seat": 2, "name": "玩家2", "role": "游侠"},
        {"seat": 3, "name": "玩家3", "role": "法师"},
    ]
    canvas = RecordingCanvas()

    layout = render.render_lobby(
        canvas, lobby, players=players, your_seat=2, room_code="192.168.1.5:8765"
    )

    texts = " ".join(text for text, *_ in canvas.texts)
    assert "创建者" in texts  # Host 徽标
    assert "坑位暂空" in texts and "＋" in texts
    assert "192.168.1.5:8765" in texts and "复制" in texts
    assert "未准备" in texts and "已准备" in texts
    # 未准备玩家（seat 3）是暗色底。
    card3 = render.lobby_card_rect(2, layout)
    assert any(
        (x, y, w, h) == card3 and fill == render.UNREADY_CARD_BG
        for x, y, w, h, fill, _outline in canvas.rects
    )
    # 已准备玩家（seat 2）用职业 fallback 渐变的基色。
    card2 = render.lobby_card_rect(1, layout)
    ready_fills = {
        fill
        for x, y, w, h, fill, _outline in canvas.rects
        if x == card2[0] and w == card2[2] and fill is not None
    }
    assert render.role_background_color("游侠") in ready_fills
    # 准备前后都用高清职业大图（assets/bg_*.png）铺满竖卡。
    drawn_paths = [path for _x, _y, path, _size, _w, _h in canvas.images]
    assert render.role_background_path("游侠") in drawn_paths
    assert render.role_background_path("战士") in drawn_paths
    assert render.role_background_path("法师") in drawn_paths
    assert render.role_asset_path("法师") not in drawn_paths
    # Host 竖卡有青色边框。
    card1 = render.lobby_card_rect(0, layout)
    assert any(
        (x, y, w, h) == card1 and outline == theme_module.DEFAULT_THEME.card_outline
        for x, y, w, h, _fill, outline in canvas.rects
    )


def test_lobby_card_art_follows_seat_role_not_seat_order():
    """立绘按大厅座位上的实际职业选，而不是按座位顺序套默认角色。"""
    lobby = make_lobby(capacity=2, ready=(1,), occupied=(1, 2))
    lobby["seats"][0]["role"] = "法师"      # seat 1 选了法师
    lobby["seats"][1]["role"] = "医师"      # seat 2 未准备，选了医师
    players = [
        {"seat": 1, "name": "玩家1", "role": "战士"},   # 对局快照仍是默认职业
        {"seat": 2, "name": "玩家2", "role": "游侠"},
    ]
    canvas = RecordingCanvas()

    render.render_lobby(canvas, lobby, players=players, your_seat=1,
                        room_code="192.168.1.5:8765")

    paths = [path for _x, _y, path, _size, _w, _h in canvas.images]
    assert render.role_background_path("法师") in paths
    assert render.role_background_path("医师") in paths
    assert render.role_background_path("战士") not in paths
    texts = " ".join(text for text, *_ in canvas.texts)
    assert "法师 · 已准备" in texts


def test_lobby_room_code_and_copy_button_click():
    lobby = make_lobby(capacity=2)
    layout = render.make_lobby_layout(2)
    click = (
        layout.copy_rect[0] + layout.copy_rect[2] // 2,
        layout.copy_rect[1] + layout.copy_rect[3] // 2,
    )
    assert input_module.handle_lobby_click(click, lobby, layout=layout) == {
        "type": "ui",
        "action": "copy_room",
    }


def test_lobby_start_button_reads_can_start():
    lobby = make_lobby(capacity=2, ready=(1, 2))
    lobby["can_start"] = True
    canvas = RecordingCanvas()
    layout = render.render_lobby(canvas, lobby, your_seat=1)
    assert any(text == "开始游戏" for text, *_ in canvas.texts)
    start = layout.start_rect
    click = (start[0] + 4, start[1] + 4)
    assert input_module.handle_lobby_click(
        click, lobby, layout=layout, your_seat=1
    ) == {"type": "start"}


# ---- 配色枚举 ----
# 主题还原 fixture 在 tests/conftest.py 里（全测试统一，不依赖本文件）。


def _theme_colors(theme):
    """主题里定义过的所有颜色（含 tile_colors 的 value）。"""
    colors = set()
    for value in vars(theme).values():
        if isinstance(value, tuple) and len(value) == 3:
            colors.add(value)
        elif isinstance(value, dict):
            colors.update(value.values())
    return colors


def test_switching_theme_changes_rendered_colors():
    chapter_map = load_map("chapter1")
    view = make_view(players=[make_player(1)])

    theme_module.use_theme("default")
    light_canvas = RecordingCanvas()
    render.render(light_canvas, view, chapter_map)

    theme_module.use_theme("dark")
    dark_canvas = RecordingCanvas()
    render.render(dark_canvas, view, chapter_map)

    assert light_canvas.cleared == [theme_module.DEFAULT_THEME.background]
    assert dark_canvas.cleared == [theme_module.DARK_THEME.background]
    assert {r[4] for r in light_canvas.rects} != {r[4] for r in dark_canvas.rects}
    assert theme_module.DARK_THEME.text in dark_canvas.text_colors
    assert theme_module.DEFAULT_THEME.text in light_canvas.text_colors


def test_all_rendered_colors_come_from_active_theme():
    chapter_map = load_map("chapter1")
    view = make_view(players=[make_player(1)])

    theme_module.use_theme("dark")
    canvas = RecordingCanvas()
    render.render(canvas, view, chapter_map)

    palette = _theme_colors(theme_module.DARK_THEME)
    assert set(canvas.text_colors) <= palette
    assert {r[4] for r in canvas.rects if r[4] is not None} <= palette
    assert {r[5] for r in canvas.rects if r[5] is not None} <= palette


def test_use_theme_rejects_unknown_name():
    with pytest.raises(ValueError):
        theme_module.use_theme("rainbow")


def test_theme_switch_does_not_leak_to_next_test():
    """前一个测试把主题切成 dark 不还原，下一个测试仍应是 default（conftest 兜底）。"""
    assert theme_module.active_theme().name == "default"
    theme_module.use_theme("dark")
    assert theme_module.active_theme().name == "dark"
    # 故意不还原：靠 tests/conftest.py 的 autouse fixture 给下一个测试还原。


def test_theme_is_default_after_previous_test_switched():
    assert theme_module.active_theme().name == "default"


def test_dark_theme_has_all_fields_and_same_shape():
    assert set(theme_module.THEMES) == {"default", "dark"}
    assert theme_module.THEMES["dark"].name == "dark"
    assert (
        theme_module.DEFAULT_THEME.tile_colors.keys()
        == theme_module.DARK_THEME.tile_colors.keys()
    )


# ---- 与真实快照的接线 ----


def test_real_session_snapshot_renders_player_cards():
    game_session = build_local_session("chapter1", 4)
    view = game_session.snapshot()
    chapter_map = load_map("chapter1")
    canvas = RecordingCanvas()

    layout = render.render(canvas, view, chapter_map, your_seat=1)

    assert len(layout.player_cards) == 4
    texts = " ".join(text for text, *_ in canvas.texts)
    assert "玩家1" in texts and "玩家2" in texts


def test_snapshot_carries_v14_card_fields():
    """右信息卡的数据来源：状态机快照带六大属性与派生值。"""
    game_session = build_local_session("chapter1", 2)
    player_view = game_session.snapshot()["players"][0]

    assert set(player_view["attributes"]) == {
        "力量", "敏捷", "体质", "智力", "感知", "魅力"
    }
    for key in ("ac", "move", "attack", "strength", "stamina", "max_stamina",
                "mana", "max_mana", "hit_bonus", "damage_dice"):
        assert key in player_view
    assert player_view["ac"] == game_session.players[0].ac
    assert player_view["hit_bonus"] == game_session.players[0].hit_bonus
    assert player_view["damage_dice"] == game_session.players[0].damage_dice


# ---- 控制器接线：信息卡展开是纯本地状态 ----


def test_local_controller_toggles_card_without_touching_session():
    from game import main as main_module

    chapter_map = load_map("chapter1")
    game_session = build_local_session("chapter1", 2, chapter_map=chapter_map)
    controller = main_module.LocalController(game_session, chapter_map)
    before = controller.view

    controller.dispatch({"type": "ui", "action": "toggle_card", "seat": 1})

    assert controller.expanded_cards == {1}
    assert controller.view is before  # 不触发状态机结算
    controller.dispatch({"type": "ui", "action": "toggle_card", "seat": 1})
    assert controller.expanded_cards == set()


def test_remote_controller_keeps_ui_actions_local():
    from game import main as main_module

    class FakeClient:
        def __init__(self):
            self.sent = []

        def send_intent(self, intent):
            self.sent.append(intent)

        def close(self):
            pass

    controller = main_module.RemoteController(load_map("chapter1"))
    controller.client = FakeClient()
    controller.dispatch({"type": "ui", "action": "toggle_card", "seat": 2})

    assert controller.expanded_cards == {2}
    assert controller.client.sent == []


def test_room_code_uses_lan_ip_for_local_host(monkeypatch):
    from game import main as main_module

    class Client:
        host = "127.0.0.1"
        port = 8765

    class Controller:
        client = Client()

    monkeypatch.setattr(main_module, "_lan_ip", lambda: "192.168.1.5")
    assert main_module._room_code(Controller()) == "192.168.1.5:8765"

    class RemoteClient:
        host = "10.0.0.9"
        port = 9999

    Controller.client = RemoteClient()
    assert main_module._room_code(Controller()) == "10.0.0.9:9999"


def test_run_ui_click_card_toggle_expands_then_collapses(monkeypatch):
    pygame = pytest.importorskip("pygame")
    from game import main as main_module

    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    chapter_map = load_map("chapter1")
    game_session = build_local_session("chapter1", 2, chapter_map=chapter_map)
    controller = main_module.LocalController(game_session, chapter_map)
    layout = render.layout_for_view(chapter_map, controller.view)
    toggle = render.player_card_toggle_rect(0, layout)
    click = (toggle[0] + toggle[2] // 2, toggle[1] + toggle[3] // 2)

    events_iter = iter(
        [
            [pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=click)],
            [pygame.event.Event(pygame.QUIT)],
        ]
    )

    main_module.run_ui(controller, pump=lambda: next(events_iter, []), frames=4)

    assert controller.expanded_cards == {1}
    assert controller.view["players"][0]["seat"] == 1

# ---- 敌人立绘（assets/enemy_*.png）----


def make_enemy(name, index=0, pos=(1, 1), **extra):
    enemy = {
        "index": index,
        "name": name,
        "hp": 8,
        "max_hp": 8,
        "boss": name == "Boss",
        "down": False,
        "pos": list(pos),
        "range": 1,
        "move_points": 3,
    }
    enemy.update(extra)
    return enemy


def test_enemy_asset_files_cover_every_template():
    """config.ENEMIES 里的每个敌人都要有立绘，避免新增敌人时静默退化成色块。"""
    for name in config.ENEMIES:
        path = render.enemy_asset_path(name)
        assert path is not None, name
        assert Path(path).is_file()


def test_enemy_row_draws_34px_avatar():
    chapter_map = load_map("chapter1")
    view = make_view(enemies=[make_enemy("杂兵")])
    canvas = RecordingCanvas()

    render.render(canvas, view, chapter_map)

    avatars = [
        (path, size)
        for _x, _y, path, size, _w, _h in canvas.images
        if size == 34
    ]
    assert ("enemy_grunt.png", 34) == (
        Path(avatars[0][0]).name,
        avatars[0][1],
    )


def test_enemy_map_tile_draws_sprite_instead_of_color_block():
    chapter_map = load_map("chapter1")
    view = make_view(players=[], enemies=[make_enemy("射手")])
    canvas = RecordingCanvas()
    layout = render.layout_for_view(chapter_map, view)

    render.render(canvas, view, chapter_map, layout=layout)

    # 地图格：tile - 8 = 40，贴射手立绘；同时不再画阵营色块。
    tile_icons = [
        path for _x, _y, path, size, _w, _h in canvas.images
        if size == layout.tile_size - 8
    ]
    assert [Path(path).name for path in tile_icons] == ["enemy_shooter.png"]
    enemy_fill = theme_module.DEFAULT_THEME.enemy_ranged
    assert all(fill != enemy_fill for _x, _y, _w, _h, fill, _o in canvas.rects)


def test_down_enemy_sprite_gets_red_cross():
    chapter_map = load_map("chapter1")
    view = make_view(players=[], enemies=[make_enemy("Boss", down=True)])
    canvas = RecordingCanvas()

    render.render(canvas, view, chapter_map)

    paths = [Path(path).name for _x, _y, path, _s, _w, _h in canvas.images]
    assert "enemy_boss.png" in paths
    assert "X" in [text for text, *_ in canvas.texts]


def test_unknown_enemy_name_falls_back_to_color_block():
    chapter_map = load_map("chapter1")
    view = make_view(players=[], enemies=[make_enemy("未知敌人")])
    canvas = RecordingCanvas()

    render.render(canvas, view, chapter_map)

    assert render.enemy_asset_path("未知敌人") is None
    assert all("enemy_" not in path for _x, _y, path, _s, _w, _h in canvas.images)
    texts = " ".join(text for text, *_ in canvas.texts)
    assert "未知敌人" in texts
