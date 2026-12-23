"""主菜单状态机（纯模型，不依赖 pygame / socket）。

无参数启动时先进入主菜单：标题 + 三个按钮（单机对局 / 创建房间 / 加入房间）。
主菜单页另有「玩家名称」输入行，创建房间与加入房间共用这一个名称（随入房握手
`hello` / `claim_host` 发给服务器，留空则不发送）；单机流程不使用名称。
每个流程有自己的参数页——单机选 1–4 人、创建房间选 2–4 人与端口（默认
8765，可留空）、加入房间填 ``ip[:port]``。渲染与输入都以最小画布 / 字符串
按键为端口，可在无显示器环境下测试；pygame 适配在入口接线（#41）里做。
"""

from __future__ import annotations

import os as _os
from dataclasses import dataclass

from game import config
from game.ui.theme import DEFAULT_THEME, active_theme

DEFAULT_PORT = 8765

# 玩家名称上限（与服务器 `MAX_NAME_LENGTH` 一致；超长就地拒绝、不截断）。
MAX_NAME_LENGTH = 32

# 窗口尺寸与布局常量（渲染与点击命中共用）。
WIDTH = 720
HEIGHT = 520
MARGIN = 40
BUTTON_W = 360
BUTTON_H = 48
BUTTON_X = (WIDTH - BUTTON_W) // 2
MENU_TOP = 196
MENU_GAP = 56
OPTION_TOP = 170
OPTION_GAP = 56
MODE_TOP = 338
MODE_H = 44
MODE_GAP = 16
NAME_TOP = 372
NAME_H = 40
CONFIRM_Y = 430
CONFIRM_W = 160
CONFIRM_H = 44

# 背景图（整窗铺满）与内容面板：图上是彩色插画，文字与按钮要垫一层半透明
# 面板才读得清；面板用主题的 panel_bg（浅色），文字沿用 theme.text 的深色。
MENU_BG_FILE = "menu_bg.png"
MENU_PANEL = (150, 150, 420, 350)   # 首页按钮区面板
PAGE_PANEL = (24, 72, 672, 430)     # 参数页（人数 / 地址）面板
PANEL_ALPHA = 225            # 面板底色 alpha（偏实，保证按钮与文字清晰）

_ASSETS_ROOT = _os.path.normpath(
    _os.path.join(_os.path.dirname(__file__), "..", "..", "assets")
)


def background_path():
    """主菜单背景图 ``assets/menu_bg.png`` 的绝对路径；缺图返回 None。"""
    path = _os.path.join(_ASSETS_ROOT, MENU_BG_FILE)
    return path if _os.path.isfile(path) else None


def _alpha_rect(canvas, rect, color, alpha):
    """半透明矩形；画布没有 alpha 能力时退回不透明，保证内容仍可读。"""
    x, y, w, h = rect
    draw = getattr(canvas, "rect_alpha", None)
    if callable(draw):
        draw(x, y, w, h, color, alpha)
    else:
        canvas.rect(x, y, w, h, color, None)


def _text_width(text, size):
    """粗估文本宽度（中文按全宽、ASCII 按 0.55 宽），用于按钮文字居中。"""
    return sum(size if ord(char) > 127 else int(size * 0.55) for char in text)


def _centered_x(text, size, rect):
    x, _y, w, _h = rect
    return x + max(0, (w - _text_width(text, size)) // 2)

# 旧模块级颜色常量：仅供兼容，新代码勿引用（绘制请用 active_theme()）。
# 这些是默认主题的快照值，切主题后不会跟着变。
BACKGROUND = DEFAULT_THEME.background
TEXT_COLOR = DEFAULT_THEME.text
MUTED = DEFAULT_THEME.muted
ACCENT = DEFAULT_THEME.accent
SELECTED = DEFAULT_THEME.selected
BUTTON_COLOR = DEFAULT_THEME.button
DANGER = DEFAULT_THEME.danger

SCREEN_MENU = "menu"
SCREEN_SINGLE = "single"
SCREEN_CREATE = "create"
SCREEN_JOIN = "join"

SCREEN_TITLES = {
    SCREEN_SINGLE: "单机对局",
    SCREEN_CREATE: "创建房间",
    SCREEN_JOIN: "加入房间",
}

MENU_BUTTONS = (
    (SCREEN_SINGLE, "单机对局"),
    (SCREEN_CREATE, "创建房间"),
    (SCREEN_JOIN, "加入房间"),
)

ACTION_SINGLE = "start_single"
ACTION_HOST = "start_host"
ACTION_JOIN = "start_join"

# 创建房间页的二选一：是否按玩家名称从存档恢复角色（默认新开）。
MODE_OPTIONS = ((False, "新开游戏"), (True, "加载存档"))


class MenuError(ValueError):
    """菜单参数不合法：人数、端口或地址越界。"""


@dataclass(frozen=True)
class MenuAction:
    """菜单确认后的开局决定；由入口接线（#41）负责真正启动对局。"""

    kind: str
    players: int = 2
    host: str = ""
    port: int = DEFAULT_PORT
    load_save: bool = False
    name: str = ""


def parse_address(text, default_port=DEFAULT_PORT):
    """解析 ``ip`` 或 ``ip:port``；空地址或非法端口抛 MenuError。"""
    text = text.strip()
    if not text:
        raise MenuError("请填写 Host 地址，例如 192.168.1.5:8765")
    host, sep, port = text.rpartition(":")
    if not sep:
        return text, default_port
    if not host:
        raise MenuError(f"地址缺少 IP：{text}")
    try:
        value = int(port)
    except ValueError:
        raise MenuError(f"端口必须是数字：{text}") from None
    if not 1 <= value <= 65535:
        raise MenuError(f"端口需在 1–65535 之间：{value}")
    return host, value


class MainMenu:
    """主菜单与三个参数页的状态机。"""

    def __init__(self):
        self.screen = SCREEN_MENU
        self.players = 2
        self.port_text = str(DEFAULT_PORT)
        self.address = ""
        self.load_save = False
        # 主菜单页统一输入的玩家名称（创建 / 加入共用，单机不用）。
        self.name = ""
        self.name_editing = False
        # 编辑态光标闪烁开关：由入口每帧按时间翻转，纯模型默认常亮。
        self.caret_on = True
        self.error = ""
        # 加入房间页地址输入框的光标位置（0..len(address)）；光标之前的字符
        # 会被退格删掉，所以可以点到/移到中间再改，不必只能从尾巴删。
        self.address_caret = 0

    # ---- 页面切换 ----

    def open(self, screen):
        if screen not in SCREEN_TITLES:
            raise MenuError(f"未知菜单页：{screen}")
        self.screen = screen
        self.name_editing = False
        self.error = ""
        if screen == SCREEN_SINGLE:
            self.players = min(max(self.players, 1), 4)
        elif screen == SCREEN_CREATE:
            self.players = min(max(self.players, 2), 4)
        elif screen == SCREEN_JOIN:
            # 进页面时光标落在已有地址末尾（继续输入的手感）。
            self.address_caret = len(self.address)

    def back(self):
        self.screen = SCREEN_MENU
        self.name_editing = False
        self.error = ""

    # ---- 参数 ----

    def set_players(self, count):
        low, high = (1, 4) if self.screen == SCREEN_SINGLE else (2, 4)
        if not low <= count <= high:
            raise MenuError(f"人数需在 {low}–{high} 之间：{count}")
        self.players = count
        self.error = ""

    def set_save_mode(self, load_save):
        """创建房间页：True=加载存档（按名恢复角色），False=新开游戏。"""
        self.load_save = bool(load_save)
        self.error = ""

    def set_name(self, text):
        """主菜单页：整体设置玩家名称（超过上限抛 MenuError，不截断）。"""
        text = str(text)
        if len(text) > MAX_NAME_LENGTH:
            raise MenuError(f"名称最多 {MAX_NAME_LENGTH} 个字符")
        self.name = text
        self.error = ""

    def append_name(self, text):
        """追加名称文本（中文整段也一次追加）；超长只提示不回退已输入内容。"""
        if not text:
            return
        if len(self.name) + len(text) > MAX_NAME_LENGTH:
            self.error = f"名称最多 {MAX_NAME_LENGTH} 个字符"
            return
        self.name += text
        self.error = ""

    def port_value(self):
        text = self.port_text.strip()
        if not text:
            return DEFAULT_PORT
        try:
            value = int(text)
        except ValueError:
            raise MenuError(f"端口必须是数字：{text}") from None
        if not 1 <= value <= 65535:
            raise MenuError(f"端口需在 1–65535 之间：{value}")
        return value

    def append_char(self, char):
        """名称 / 端口 / 地址输入；加入房间页在光标处插入。"""
        if len(char) != 1:
            return
        if self.screen == SCREEN_MENU:
            if self.name_editing:
                self.append_name(char)
            return
        if self.screen == SCREEN_CREATE:
            char = normalize_input(char)
            if not char or not char.isascii():
                return
            self.port_text = (self.port_text + char)[:5]
        elif self.screen == SCREEN_JOIN:
            char = normalize_input(char)
            if not char or not char.isascii():
                return
            if len(self.address) >= 40:
                return
            caret = min(self.address_caret, len(self.address))
            self.address = self.address[:caret] + char + self.address[caret:]
            self.address_caret = caret + 1
        else:
            return
        self.error = ""

    def backspace(self):
        if self.screen == SCREEN_MENU:
            if self.name_editing:
                self.name = self.name[:-1]
                self.error = ""
            return
        if self.screen == SCREEN_CREATE:
            self.port_text = self.port_text[:-1]
        elif self.screen == SCREEN_JOIN:
            # 删光标前一个字符（不再固定删末尾），这样中间打错也能就地改。
            caret = min(self.address_caret, len(self.address))
            if caret == 0:
                return
            self.address = self.address[:caret - 1] + self.address[caret:]
            self.address_caret = caret - 1
        else:
            return
        self.error = ""

    def delete_forward(self):
        """加入房间页：删光标后一个字符（Delete 键）。"""
        if self.screen != SCREEN_JOIN:
            return
        caret = min(self.address_caret, len(self.address))
        if caret >= len(self.address):
            return
        self.address = self.address[:caret] + self.address[caret + 1:]
        self.error = ""

    def move_address_caret(self, delta):
        """加入房间页：左右移动光标（-1 左 / +1 右）。"""
        if self.screen != SCREEN_JOIN:
            return
        self.address_caret = min(max(self.address_caret + delta, 0), len(self.address))

    def set_address_caret(self, position):
        """加入房间页：把光标放到指定位置（点击输入框 / Home / End）。"""
        if self.screen != SCREEN_JOIN:
            return
        self.address_caret = min(max(int(position), 0), len(self.address))

    # ---- 确认 ----

    def confirm(self):
        """当前页合法时返回 MenuAction；主菜单页返回 None；非法抛 MenuError。"""
        if self.screen == SCREEN_MENU:
            return None
        if self.screen == SCREEN_SINGLE:
            return MenuAction(ACTION_SINGLE, players=self.players)
        if self.screen == SCREEN_CREATE:
            return MenuAction(
                ACTION_HOST,
                players=self.players,
                port=self.port_value(),
                load_save=self.load_save,
                name=self.name,
            )
        host, port = parse_address(self.address)
        return MenuAction(ACTION_JOIN, host=host, port=port, name=self.name)


# ---- 布局（渲染与点击共用）----


def button_rects():
    return {
        key: (BUTTON_X, MENU_TOP + index * MENU_GAP, BUTTON_W, BUTTON_H)
        for index, (key, _) in enumerate(MENU_BUTTONS)
    }


def option_rect(index):
    return (BUTTON_X, OPTION_TOP + index * OPTION_GAP, BUTTON_W, BUTTON_H)


def mode_rects():
    """创建房间页「新开游戏 / 加载存档」两个按钮的矩形，键是 load_save。"""
    width = (BUTTON_W - MODE_GAP) // 2
    return {
        load_save: (BUTTON_X + index * (width + MODE_GAP), MODE_TOP, width, MODE_H)
        for index, (load_save, _) in enumerate(MODE_OPTIONS)
    }


def name_rect():
    """主菜单页「玩家名称」输入行的矩形（创建房间与加入房间共用）。"""
    return (BUTTON_X, NAME_TOP, BUTTON_W, NAME_H)


# ---- 加入房间页的地址输入框 ----
JOIN_INPUT_TOP = 168
JOIN_INPUT_H = 44


def join_input_rect():
    """加入房间页「Host 地址」输入框：（整行宽，带边框的输入框）。"""
    return (MARGIN, JOIN_INPUT_TOP, WIDTH - 2 * MARGIN, JOIN_INPUT_H)


def caret_index_from_x(text, offset_x, size):
    """把输入框内的相对 x 换算成光标下标（点击定位光标用，按字宽粗估）。"""
    if offset_x <= 0:
        return 0
    used = 0
    for index, char in enumerate(text):
        used += size if ord(char) > 127 else int(size * 0.55)
        if offset_x < used:
            return index
    return len(text)


# 中文输入法直接打出来的全角符号/数字：地址与端口只认 ASCII，先归一化再收下，
# 否则玩家在中文状态下敲「：」「１」会被静默丢掉，看起来就是「输不进去」。
_FULLWIDTH_CHARS = {
    "：": ":", "；": ":", ";": ":",
    "。": ".", "．": ".", "·": ".",
    "－": "-", "—": "-", "／": "/", "　": "",
}
_FULLWIDTH_CHARS.update({chr(0xFF10 + digit): str(digit) for digit in range(10)})


def normalize_input(char):
    """把全角字符还原成 ASCII；空白类返回空串。"""
    return _FULLWIDTH_CHARS.get(char, char)


def confirm_rect():
    return (BUTTON_X, CONFIRM_Y, CONFIRM_W, CONFIRM_H)


def back_rect():
    return (BUTTON_X + CONFIRM_W + 40, CONFIRM_Y, CONFIRM_W, CONFIRM_H)


def _inside(rect, x, y):
    rx, ry, rw, rh = rect
    return rx <= x < rx + rw and ry <= y < ry + rh


def _options(menu):
    low = 1 if menu.screen == SCREEN_SINGLE else 2
    return [(low + index, f"{low + index} 人") for index in range(4 - low + 1)]


# ---- 渲染（最小画布接口：clear / rect / text）----


def _draw_background(canvas):
    """整窗铺满背景图；画布不支持画图或缺图时保留纯色底。"""
    path = background_path()
    if path is None:
        return
    cover = getattr(canvas, "image_cover", None)
    if callable(cover):
        cover(0, 0, path, WIDTH, HEIGHT)
        return
    image = getattr(canvas, "image", None)
    if callable(image):
        image(0, 0, path, width=WIDTH, height=HEIGHT)


def render(canvas, menu):
    """把菜单画到画布上；返回窗口尺寸 (width, height)。"""
    theme = active_theme()
    canvas.clear(theme.background)
    _draw_background(canvas)
    # 作品标题直接用背景图上的大标题，不再叠加文字。

    if menu.screen == SCREEN_MENU:
        _alpha_rect(canvas, MENU_PANEL, theme.panel_bg, PANEL_ALPHA)
        canvas.text(
            MENU_PANEL[0] + 24, 164, "请选择开局方式（点击按钮）", theme.muted, size=16
        )
        for key, label in MENU_BUTTONS:
            x, y, w, h = button_rects()[key]
            canvas.rect(x, y, w, h, theme.button, theme.card_outline)
            canvas.text(
                _centered_x(label, 22, (x, y, w, h)), y + 11, label,
                theme.text, size=22,
            )
        x, y, w, h = name_rect()
        fill = theme.selected if menu.name_editing else theme.button
        canvas.rect(x, y, w, h, fill, theme.card_outline)
        # 编辑态在名称末尾追加一条竖线当光标（闪烁由 caret_on 控制）。
        caret = "|" if menu.name_editing and menu.caret_on else ""
        shown = f"{menu.name}{caret}" or "（留空则不发送名称）"
        canvas.text(x + 12, y + 10, f"玩家名称：{shown}", theme.text, size=18)
        canvas.text(
            x + 12, y + h + 6, "点击名称行编辑，回车结束输入", theme.muted, size=13
        )
        # 开局失败后重开菜单时，把上一轮的错误留在首页底部。
        if menu.error:
            _draw_error(canvas, menu.error, theme)
        return WIDTH, HEIGHT

    _alpha_rect(canvas, PAGE_PANEL, theme.panel_bg, PANEL_ALPHA)
    canvas.text(MARGIN, 100, SCREEN_TITLES[menu.screen], theme.text, size=24)
    if menu.screen == SCREEN_JOIN:
        canvas.text(MARGIN, 132, "Host 地址", theme.text, size=18)
        x, y, w, h = join_input_rect()
        # 输入框：空着时显示灰色占位提示；有内容时在光标位置插一条竖线。
        canvas.rect(x, y, w, h, theme.button, theme.card_outline)
        if menu.address:
            caret = min(menu.address_caret, len(menu.address))
            shown = menu.address
            if menu.caret_on:
                shown = f"{shown[:caret]}｜{shown[caret:]}"
            color = theme.text
        else:
            shown = "输入 ip[:port]，例如 192.168.1.5:8765"
            color = theme.muted
        canvas.text(x + 12, y + 11, shown, color, size=18)
        canvas.text(
            MARGIN, y + h + 10,
            "回车确认，Esc 返回（←/→ 移动光标，Delete 删后一个）",
            theme.muted, size=14,
        )
    else:
        canvas.text(MARGIN, 140, "选择玩家人数：", theme.muted, size=16)
        for index, (count, label) in enumerate(_options(menu)):
            x, y, w, h = option_rect(index)
            fill = theme.selected if count == menu.players else theme.button
            canvas.rect(x, y, w, h, fill, theme.card_outline)
            canvas.text(
                _centered_x(label, 20, (x, y, w, h)), y + 11, label,
                theme.text, size=20,
            )

    if menu.screen == SCREEN_CREATE:
        for load_save, label in MODE_OPTIONS:
            x, y, w, h = mode_rects()[load_save]
            fill = theme.selected if load_save == menu.load_save else theme.button
            canvas.rect(x, y, w, h, fill, theme.card_outline)
            canvas.text(
                _centered_x(label, 18, (x, y, w, h)), y + 10, label,
                theme.text, size=18,
            )
        port = menu.port_text or f"{DEFAULT_PORT}（默认）"
        canvas.text(MARGIN, 390, f"端口：{port}", theme.text, size=18)

    x, y, w, h = confirm_rect()
    canvas.rect(x, y, w, h, theme.accent, None)
    canvas.text(_centered_x("开始", 18, (x, y, w, h)), y + 12, "开始",
                theme.on_accent, size=18)
    x, y, w, h = back_rect()
    canvas.rect(x, y, w, h, theme.button, theme.card_outline)
    canvas.text(_centered_x("返回", 18, (x, y, w, h)), y + 12, "返回",
                theme.text, size=18)

    if menu.error:
        _draw_error(canvas, menu.error, theme)
    return WIDTH, HEIGHT


def _draw_error(canvas, error, theme=None):
    """把错误文本画在窗口底部；首页与参数页共用同一位置与样式。"""
    color = (theme or active_theme()).danger
    canvas.text(MARGIN, HEIGHT - 30, error, color, size=14)


# ---- 输入（字符串按键，pygame 的名称在入口层映射）----


def handle_click(position, menu):
    """点击 → 页面切换或 MenuAction；只改菜单自身状态，不启动对局。"""
    x, y = position
    if menu.screen == SCREEN_MENU:
        if _inside(name_rect(), x, y):
            menu.name_editing = not menu.name_editing
            return None
        for key, _ in MENU_BUTTONS:
            if _inside(button_rects()[key], x, y):
                menu.open(key)
                return None
        return None

    if menu.screen == SCREEN_JOIN and _inside(join_input_rect(), x, y):
        # 点输入框：按点击位置定位光标，方便改中间打错的字符。
        menu.set_address_caret(
            caret_index_from_x(menu.address, x - join_input_rect()[0] - 12, 18)
        )
        menu.error = ""
        return None
    for index, (count, _) in enumerate(_options(menu)):
        if _inside(option_rect(index), x, y):
            menu.set_players(count)
            return None
    if menu.screen == SCREEN_CREATE:
        for load_save, rect in mode_rects().items():
            if _inside(rect, x, y):
                menu.set_save_mode(load_save)
                return None
    if _inside(confirm_rect(), x, y):
        return _confirm(menu)
    if _inside(back_rect(), x, y):
        menu.back()
    return None


def handle_key(key, menu):
    """字符串按键 → 编辑输入 / 确认 / 返回；不产生开局动作以外的副作用。"""
    if not isinstance(key, str):
        return None
    key = key.lower()
    if menu.screen == SCREEN_MENU and menu.name_editing:
        # 名称编辑态：字符统一由 TEXTINPUT 走 handle_text（支持中文），
        # 这里只处理退格与结束编辑，避免同一个字符被收两次。
        if key == "backspace":
            menu.backspace()
        elif key in ("enter", "return", "escape"):
            menu.name_editing = False
        return None
    if key == "escape":
        menu.back()
        return None
    if key in ("enter", "return"):
        if menu.screen == SCREEN_MENU:
            return None
        return _confirm(menu)
    if key == "backspace":
        menu.backspace()
        return None
    if key == "delete":
        menu.delete_forward()
        return None
    if key in ("left", "right"):
        menu.move_address_caret(-1 if key == "left" else 1)
        return None
    if key == "home":
        menu.set_address_caret(0)
        return None
    if key == "end":
        menu.set_address_caret(len(menu.address))
        return None
    if len(key) == 1:
        menu.append_char(key)
    return None


def handle_text(text, menu):
    """pygame TEXTINPUT → 名称输入；中文经 IME 组字后整段追加。"""
    if not isinstance(text, str) or not text:
        return None
    if menu.screen == SCREEN_MENU and menu.name_editing:
        menu.append_name(text)
    return None


def _confirm(menu):
    try:
        return menu.confirm()
    except MenuError as exc:
        menu.error = str(exc)
        return None
