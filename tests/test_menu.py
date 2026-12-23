"""主菜单状态机测试（issue #38）。

纯模型 + 记录画布 + 字符串按键：不需要 pygame、显示器或网络。
"""

import ast
import inspect

import pytest

from game import config
from game import menu as menu_module
from game.menu import (
    ACTION_HOST,
    ACTION_JOIN,
    ACTION_SINGLE,
    SCREEN_CREATE,
    SCREEN_JOIN,
    SCREEN_MENU,
    SCREEN_SINGLE,
    MainMenu,
    MenuError,
)


class RecordingCanvas:
    def __init__(self):
        self.rects = []
        self.texts = []

    def clear(self, color):
        pass

    def rect(self, x, y, w, h, fill=None, outline=None):
        self.rects.append((x, y, w, h))

    def text(self, x, y, text, color, *, size=16):
        self.texts.append(str(text))


def click(menu, rect):
    x, y, w, h = rect
    return menu_module.handle_click((x + w // 2, y + h // 2), menu)


def type_text(menu, text):
    for char in text:
        menu_module.handle_key(char, menu)


def test_default_screen_is_menu_with_title_and_three_buttons():
    menu = MainMenu()
    canvas = RecordingCanvas()

    menu_module.render(canvas, menu)

    assert menu.screen == SCREEN_MENU
    # 标题直接用背景图上的大标题，界面不再叠文字版本行。
    for _, label in menu_module.MENU_BUTTONS:
        assert label in canvas.texts


def test_menu_screen_shows_initial_error_from_failed_launch():
    menu = MainMenu()
    menu.error = "连接 Host 失败：目标计算机积极拒绝"
    canvas = RecordingCanvas()

    menu_module.render(canvas, menu)

    assert "连接 Host 失败：目标计算机积极拒绝" in canvas.texts
    for _, label in menu_module.MENU_BUTTONS:
        assert label in canvas.texts


def test_clicking_main_buttons_opens_each_flow():
    menu = MainMenu()

    for key, _ in menu_module.MENU_BUTTONS:
        click(menu, menu_module.button_rects()[key])
        assert menu.screen == key
        menu.back()
        assert menu.screen == SCREEN_MENU


def test_single_flow_chooses_players_and_returns_action():
    menu = MainMenu()
    click(menu, menu_module.button_rects()[SCREEN_SINGLE])

    click(menu, menu_module.option_rect(3))  # 第 4 个选项 = 4 人
    assert menu.players == 4

    action = click(menu, menu_module.confirm_rect())
    assert action == menu_module.MenuAction(ACTION_SINGLE, players=4)


def test_single_flow_rejects_out_of_range_players():
    menu = MainMenu()
    menu.open(SCREEN_SINGLE)

    for bad in (0, 5):
        with pytest.raises(MenuError):
            menu.set_players(bad)


def test_create_flow_uses_default_port_and_selected_players():
    menu = MainMenu()
    click(menu, menu_module.button_rects()[SCREEN_CREATE])

    assert menu.players == 2
    click(menu, menu_module.option_rect(1))
    assert menu.players == 3

    action = click(menu, menu_module.confirm_rect())
    assert action == menu_module.MenuAction(
        ACTION_HOST, players=3, port=menu_module.DEFAULT_PORT
    )


def test_create_flow_types_port_and_reports_invalid_value():
    menu = MainMenu()
    menu.open(SCREEN_CREATE)
    menu.port_text = ""
    type_text(menu, "9001")

    assert menu.port_value() == 9001
    assert menu.confirm() == menu_module.MenuAction(ACTION_HOST, players=2, port=9001)

    menu.port_text = "abc"
    assert menu_module.handle_key("enter", menu) is None
    assert "端口必须是数字" in menu.error

    menu.port_text = "70000"
    with pytest.raises(MenuError, match="1–65535"):
        menu.port_value()


def test_join_screen_draws_address_input_box():
    """加入房间页要把地址画成输入框（带边框 + 占位提示），不是一行裸文本。"""
    menu = MainMenu()
    menu.open(SCREEN_JOIN)
    canvas = RecordingCanvas()

    menu_module.render(canvas, menu)

    assert menu_module.join_input_rect() in canvas.rects
    assert any("192.168.1.5:8765" in text for text in canvas.texts)


def test_join_screen_shows_typed_address_inside_box():
    menu = MainMenu()
    menu.open(SCREEN_JOIN)
    menu.append_char("1")
    menu.append_char("0")
    canvas = RecordingCanvas()

    menu_module.render(canvas, menu)

    assert any(text.startswith("10") for text in canvas.texts)


def test_join_address_edits_at_caret_not_only_tail():
    """地址可以在光标处插入/退格，不再只能删末尾。"""
    menu = MainMenu()
    menu.open(SCREEN_JOIN)
    for char in "1925":
        menu.append_char(char)

    menu.set_address_caret(2)      # 19|25
    menu.append_char(".")
    assert menu.address == "19.25"
    assert menu.address_caret == 3

    menu.backspace()               # 删掉刚插入的 '.'
    assert menu.address == "1925"
    assert menu.address_caret == 2

    menu.delete_forward()          # 删光标后的 '2'
    assert menu.address == "195"


def test_join_address_caret_keys_and_click():
    menu = MainMenu()
    menu.open(SCREEN_JOIN)
    for char in "10":
        menu.append_char(char)

    menu_module.handle_key("left", menu)
    assert menu.address_caret == 1
    menu_module.handle_key("home", menu)
    assert menu.address_caret == 0
    menu_module.handle_key("end", menu)
    assert menu.address_caret == 2

    x, y, _w, h = menu_module.join_input_rect()
    menu_module.handle_click((x + 12, y + h // 2), menu)
    assert menu.address_caret == 0


def test_join_address_accepts_fullwidth_and_semicolon_as_colon():
    """中文输入法下敲出的「：」「；」「１」要归一化成 ASCII 再收下。"""
    menu = MainMenu()
    menu.open(SCREEN_JOIN)
    for char in ("1", "９", "；", "2", "：", "１"):
        menu.append_char(char)
    assert menu.address == "19:2:1"

    # 中文等非 ASCII 字符不能进地址
    menu.append_char("中")
    assert menu.address == "19:2:1"


def test_normalize_input_maps_fullwidth_punctuation():
    assert menu_module.normalize_input("：") == ":"
    assert menu_module.normalize_input("；") == ":"
    assert menu_module.normalize_input("１") == "1"
    assert menu_module.normalize_input("　") == ""
    assert menu_module.normalize_input("a") == "a"


def test_join_flow_types_address_and_returns_action():
    menu = MainMenu()
    click(menu, menu_module.button_rects()[SCREEN_JOIN])

    type_text(menu, "192.168.1.5:9000")
    action = menu_module.handle_key("enter", menu)

    assert action == menu_module.MenuAction(
        ACTION_JOIN, host="192.168.1.5", port=9000
    )


def test_join_flow_reports_empty_or_bad_address():
    menu = MainMenu()
    menu.open(SCREEN_JOIN)

    assert menu_module.handle_key("enter", menu) is None
    assert "请填写 Host 地址" in menu.error

    menu.address = ":8899"
    with pytest.raises(MenuError, match="缺少 IP"):
        menu.confirm()


def test_backspace_and_escape_edit_or_leave_screen():
    menu = MainMenu()
    menu.open(SCREEN_JOIN)
    type_text(menu, "10.0.0.2:8765")

    menu_module.handle_key("backspace", menu)
    assert menu.address == "10.0.0.2:876"

    menu_module.handle_key("escape", menu)
    assert menu.screen == SCREEN_MENU
    assert menu.error == ""


def test_clicking_back_button_returns_to_menu():
    menu = MainMenu()
    menu.open(SCREEN_SINGLE)

    click(menu, menu_module.back_rect())

    assert menu.screen == SCREEN_MENU


def test_confirm_on_menu_screen_does_nothing():
    menu = MainMenu()

    assert menu.confirm() is None
    assert menu_module.handle_key("enter", menu) is None


def test_render_shows_selected_players_port_and_error():
    menu = MainMenu()
    menu.open(SCREEN_CREATE)
    menu.set_players(3)
    menu.port_text = "9000"
    menu.error = "还有玩家未准备"
    canvas = RecordingCanvas()

    menu_module.render(canvas, menu)

    assert "创建房间" in canvas.texts
    assert "3 人" in canvas.texts
    assert any("端口" in text and "9000" in text for text in canvas.texts)
    assert "还有玩家未准备" in canvas.texts
    assert "开始" in canvas.texts
    assert "返回" in canvas.texts


def test_create_page_defaults_to_new_game_and_lists_both_modes():
    menu = MainMenu()
    menu.open(SCREEN_CREATE)
    canvas = RecordingCanvas()

    menu_module.render(canvas, menu)

    assert menu.load_save is False
    assert "新开游戏" in canvas.texts
    assert "加载存档" in canvas.texts
    assert menu.confirm().load_save is False


def test_clicking_mode_buttons_switches_between_new_and_load():
    menu = MainMenu()
    menu.open(SCREEN_CREATE)

    click(menu, menu_module.mode_rects()[True])
    assert menu.load_save is True
    assert menu.confirm().load_save is True

    click(menu, menu_module.mode_rects()[False])
    assert menu.load_save is False
    assert menu.confirm().load_save is False


def test_save_mode_is_remembered_after_leaving_create_page():
    menu = MainMenu()
    menu.open(SCREEN_CREATE)
    menu.set_save_mode(True)

    menu.back()
    menu.open(SCREEN_CREATE)

    assert menu.load_save is True
    assert menu.error == ""


def test_parse_address_accepts_host_only_and_rejects_bad_port():
    assert menu_module.parse_address("10.0.0.2") == (
        "10.0.0.2",
        menu_module.DEFAULT_PORT,
    )
    assert menu_module.parse_address("10.0.0.2:9000") == ("10.0.0.2", 9000)

    with pytest.raises(MenuError):
        menu_module.parse_address("10.0.0.2:abc")
    with pytest.raises(MenuError):
        menu_module.parse_address("")


def test_menu_is_pure_model_without_socket_or_pygame_imports():
    imported = set()
    for node in ast.walk(ast.parse(inspect.getsource(menu_module))):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])

    assert "socket" not in imported
    assert "pygame" not in imported


# ---- 玩家名称输入（主菜单统一，v1.4）----


def test_player_name_defaults_empty_and_is_shared_by_host_and_join():
    menu = MainMenu()
    assert menu.name == ""
    assert menu.name_editing is False
    # 未填写名称时两个联机流程都不带 name。
    menu.open(SCREEN_CREATE)
    assert menu.confirm().name == ""
    menu.back()
    menu.open(SCREEN_JOIN)
    menu.address = "10.0.0.2:9000"
    assert menu.confirm().name == ""

    menu.set_name("张三")
    menu.open(SCREEN_CREATE)
    assert menu.confirm().name == "张三"
    menu.back()
    menu.open(SCREEN_JOIN)
    assert menu.confirm().name == "张三"


def test_single_flow_does_not_carry_player_name():
    menu = MainMenu()
    menu.set_name("张三")
    menu.open(SCREEN_SINGLE)

    assert menu.confirm() == menu_module.MenuAction(ACTION_SINGLE, players=2)
    assert menu.confirm().name == ""


def test_clicking_name_row_edits_name_with_text_input():
    menu = MainMenu()
    click(menu, menu_module.name_rect())
    assert menu.name_editing is True

    menu_module.handle_text("张", menu)
    menu_module.handle_text("三", menu)

    assert menu.name == "张三"

    click(menu, menu_module.name_rect())
    assert menu.name_editing is False
    # 结束编辑后再来的 TEXTINPUT 不写入。
    menu_module.handle_text("四", menu)
    assert menu.name == "张三"


def test_text_input_is_ignored_outside_name_editor():
    menu = MainMenu()

    menu_module.handle_text("张", menu)

    assert menu.name == ""
    assert menu.error == ""


def test_name_editor_backspace_and_enter_finish_editing():
    menu = MainMenu()
    click(menu, menu_module.name_rect())
    menu_module.handle_text("张三", menu)

    menu_module.handle_key("backspace", menu)
    assert menu.name == "张"

    menu_module.handle_key("enter", menu)
    assert menu.name_editing is False
    assert menu.name == "张"


def test_name_over_limit_is_rejected_without_truncating():
    menu = MainMenu()
    limit = menu_module.MAX_NAME_LENGTH
    menu.set_name("a" * limit)

    with pytest.raises(MenuError, match="名称最多"):
        menu.set_name("a" * (limit + 1))

    click(menu, menu_module.name_rect())
    menu_module.handle_text("中", menu)
    assert len(menu.name) == limit
    assert "名称最多" in menu.error


def test_menu_render_shows_player_name_row():
    menu = MainMenu()
    menu.name = "张三"
    canvas = RecordingCanvas()

    menu_module.render(canvas, menu)

    assert any("玩家名称" in text and "张三" in text for text in canvas.texts)
    assert any("点击名称行编辑" in text for text in canvas.texts)


def test_opening_another_screen_leaves_name_editor():
    menu = MainMenu()
    click(menu, menu_module.name_rect())

    menu.open(SCREEN_CREATE)
    assert menu.name_editing is False

    menu.back()
    click(menu, menu_module.name_rect())
    menu.back()
    assert menu.name_editing is False


def test_name_editor_renders_blinking_caret():
    menu = MainMenu()
    click(menu, menu_module.name_rect())
    menu_module.handle_text("张三", menu)

    canvas = RecordingCanvas()
    menu_module.render(canvas, menu)
    assert any("玩家名称：张三|" in text for text in canvas.texts)

    menu.caret_on = False
    canvas = RecordingCanvas()
    menu_module.render(canvas, menu)
    assert any("玩家名称：张三" in text for text in canvas.texts)
    assert not any("|" in text for text in canvas.texts)


def test_empty_name_shows_placeholder_until_editing():
    menu = MainMenu()
    canvas = RecordingCanvas()
    menu_module.render(canvas, menu)
    assert any("留空则不发送名称" in text for text in canvas.texts)

    click(menu, menu_module.name_rect())
    canvas = RecordingCanvas()
    menu_module.render(canvas, menu)
    assert any("玩家名称：|" in text for text in canvas.texts)


class CoverCanvas(RecordingCanvas):
    """额外记录整窗背景绘制与半透明面板的绘画布。"""

    def __init__(self):
        super().__init__()
        self.covers = []
        self.alphas = []

    def image_cover(self, x, y, path, width, height):
        self.covers.append((x, y, path, width, height))
        return True

    def rect_alpha(self, x, y, w, h, color, alpha):
        self.alphas.append((x, y, w, h, alpha))
        self.rects.append((x, y, w, h))


def test_menu_draws_background_cover_and_translucent_panel():
    """首页要有整窗背景图 + 半透明面板，文字才压在面板上而不是裸在插画上。"""
    canvas = CoverCanvas()
    menu = MainMenu()

    size = menu_module.render(canvas, menu)

    assert size == (menu_module.WIDTH, menu_module.HEIGHT)
    background = menu_module.background_path()
    assert background is not None
    assert canvas.covers == [(0, 0, background, *size)]
    assert any(rect == menu_module.MENU_PANEL for rect in canvas.rects)
    assert any(alpha < 255 for *_, alpha in canvas.alphas)
