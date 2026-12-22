"""角色创建界面测试（v1.4 spec 3.2 / 3.6，issue #78 第二阶段）。

草稿模型（属性分配 / 职业 / 技能法术 / 派生值预览）、渲染与点击翻译都用
记录画布与纯函数验证，不需要网络；控制器接线用假客户端，pygame 部分用
SDL dummy 驱动。
"""

import pytest

from game import board
from game import config
from game import main as main_module
from game.character import PlayerCharacter
from game.ui import creation as creation_module
from game.ui import input as input_module
from game.ui import render
from game.ui import theme as theme_module


class RecordingCanvas:
    def __init__(self):
        self.rects = []
        self.texts = []
        self.text_colors = []
        self.cleared = []

    def clear(self, color):
        self.cleared.append(color)

    def rect(self, x, y, w, h, fill=None, outline=None):
        self.rects.append((x, y, w, h, fill, outline))

    def text(self, x, y, text, color, *, size=16):
        self.texts.append((text, x, y, size))
        self.text_colors.append(color)


def texts_of(canvas):
    return " ".join(text for text, *_ in canvas.texts)


def centered(rect):
    x, y, w, h = rect
    return x + w // 2, y + h // 2


def make_draft(role="战士", **attributes):
    draft = creation_module.CharacterDraft("张三", role)
    draft.attributes.update(attributes)
    return draft


def full_draft(role="战士"):
    """点数分配完的草稿（直接用职业默认属性，Σ(属性-5)=33）。"""
    draft = creation_module.CharacterDraft("张三", role)
    draft.attributes.update(config.ROLES[role]["default_attributes"])
    return draft


# ---- 草稿模型 ----


def test_draft_starts_at_base_values_with_full_pool():
    draft = creation_module.CharacterDraft("张三")

    assert draft.name == "张三"
    assert draft.role == "战士"
    assert draft.attributes == {
        attribute: config.ATTRIBUTE_BASE for attribute in config.ATTRIBUTES
    }
    assert draft.remaining == config.ATTRIBUTE_POOL == 33
    assert draft.skills == set() and draft.spells == set()


def test_adjust_uses_step_one_and_respects_bounds():
    draft = creation_module.CharacterDraft()

    assert draft.adjust("力量", 1) is True
    assert draft.attributes["力量"] == 6
    assert draft.adjust("力量", -1) is True
    assert draft.attributes["力量"] == 5
    # 下限 5、上限 16。
    assert draft.adjust("力量", -1) is False
    assert draft.attributes["力量"] == 5
    for _ in range(11):
        assert draft.adjust("力量", 1) is True
    assert draft.attributes["力量"] == config.ATTRIBUTE_MAX == 16
    assert draft.adjust("力量", 1) is False
    assert draft.attributes["力量"] == 16


def test_adjust_cannot_spend_more_than_the_pool():
    draft = creation_module.CharacterDraft()
    for _ in range(11):
        draft.adjust("力量", 1)
        draft.adjust("敏捷", 1)
        draft.adjust("体质", 1)

    assert draft.spent == 33
    assert draft.remaining == 0
    assert draft.adjust("智力", 1) is False
    assert draft.attributes["智力"] == config.ATTRIBUTE_BASE


def test_select_role_resets_skill_and_spell_choices():
    draft = creation_module.CharacterDraft()
    assert draft.toggle_skill("power_strike") is True
    assert draft.skills == {"power_strike"}

    assert draft.select_role("法师") is True
    assert draft.role == "法师"
    assert draft.skills == set() and draft.spells == set()
    # 未知职业直接拒绝。
    with pytest.raises(ValueError):
        draft.select_role("盗贼")


def test_toggle_only_accepts_role_abilities():
    draft = creation_module.CharacterDraft(role="战士")

    assert draft.toggle_skill("power_strike") is True
    assert draft.toggle_skill("power_strike") is True  # 再点一次取消勾选
    assert draft.skills == set()
    # 法师法术不在战士可用列表里。
    assert draft.toggle_spell("fire_bolt") is False
    assert draft.toggle_skill("bandage") is True  # 通用技能
    assert draft.skills == {"bandage"}


def test_payload_requires_full_allocation_and_lists_choices():
    draft = creation_module.CharacterDraft("张三", "战士")
    with pytest.raises(ValueError):
        draft.payload()

    draft.attributes.update(config.ROLES["战士"]["default_attributes"])
    draft.toggle_skill("power_strike")
    draft.toggle_spell("fire_bolt")  # 不在可用列表，忽略

    payload = draft.payload()
    assert payload["role"] == "战士"
    assert payload["attributes"] == config.ROLES["战士"]["default_attributes"]
    assert payload["weapon"] is None
    assert payload["skills"] == ["power_strike"]
    assert payload["spells"] == []


def test_preview_matches_character_derived_stats():
    draft = full_draft("战士")
    preview = draft.preview()
    character = PlayerCharacter(
        "张三", "战士", 1, attributes=config.ROLES["战士"]["default_attributes"]
    )

    assert preview["hp"] == character.max_hp
    assert preview["ac"] == character.ac
    assert preview["move"] == character.move
    assert preview["hit"] == character.attack
    assert preview["damage"] == f"1d4{character.strength:+d}"
    assert preview["stamina"] == character.max_stamina
    assert preview["mana"] == character.max_mana


# ---- 渲染 ----


def test_render_create_lists_all_sections():
    draft = make_draft()
    canvas = RecordingCanvas()

    layout = render.render_create(canvas, draft)

    text = texts_of(canvas)
    assert "创建角色" in text
    assert "剩余点数" in text and "33" in text
    for attribute in config.ATTRIBUTES:
        assert attribute in text
    for role in config.ROLES:
        assert role in text
    assert "HP +6" in text and "体力 +3" in text and "魔力 +0" in text
    assert "派生值预览" in text
    for label in ("HP", "AC", "移动", "命中", "伤害", "体力", "魔力"):
        assert label in text
    assert "强力打击" in text and "包扎" in text
    assert "返回" in text and "确认创建" in text
    assert layout.width > 0 and layout.height > 0


def test_render_create_only_lists_current_role_abilities():
    canvas = RecordingCanvas()
    render.render_create(canvas, make_draft("战士"))
    assert "强力打击" in texts_of(canvas)
    assert "火焰箭" not in texts_of(canvas)

    mage = RecordingCanvas()
    render.render_create(mage, full_draft("法师"))
    assert "火焰箭" in texts_of(mage)
    assert "强力打击" not in texts_of(mage)


def test_selected_role_uses_cyan_outline():
    draft = make_draft("法师")
    canvas = RecordingCanvas()

    layout = render.render_create(canvas, draft)

    outlines = {}
    for role, rect in layout.role_rects:
        for x, y, w, h, _fill, outline in canvas.rects:
            if (x, y, w, h) == rect:
                outlines[role] = outline
    assert outlines["法师"] == theme_module.DEFAULT_THEME.card_outline
    assert outlines["战士"] == theme_module.DEFAULT_THEME.tile_outline


def test_checked_ability_draws_check_mark():
    draft = make_draft("战士")
    draft.toggle_skill("power_strike")
    canvas = RecordingCanvas()

    layout = render.render_create(canvas, draft)

    accent = theme_module.DEFAULT_THEME.accent
    checked_markers = [
        rect for rect in canvas.rects
        if rect[2] == 10 and rect[3] == 10 and rect[4] == accent
    ]
    assert len(checked_markers) == 1
    unchecked = RecordingCanvas()
    render.render_create(unchecked, make_draft("战士"))
    assert not [
        rect for rect in unchecked.rects
        if rect[2] == 10 and rect[3] == 10 and rect[4] == accent
    ]


# ---- 点击翻译 ----


def test_click_adjust_role_toggle_and_buttons():
    draft = make_draft("战士")
    layout = render.make_create_layout(draft)

    minus = layout.rows[0][1]
    plus = layout.rows[0][2]
    assert input_module.handle_create_click(
        centered(plus), draft, layout=layout
    ) == {
        "type": "ui", "action": "create_adjust", "attribute": "力量", "delta": 1,
    }
    assert input_module.handle_create_click(
        centered(minus), draft, layout=layout
    ) == {
        "type": "ui", "action": "create_adjust", "attribute": "力量", "delta": -1,
    }

    mage_rect = dict(layout.role_rects)["法师"]
    assert input_module.handle_create_click(
        centered(mage_rect), draft, layout=layout
    ) == {"type": "ui", "action": "create_role", "role": "法师"}

    skill_id, skill_rect = layout.skill_rows[0]
    assert input_module.handle_create_click(
        centered(skill_rect), draft, layout=layout
    ) == {
        "type": "ui", "action": "create_toggle_skill", "skill_id": skill_id["id"],
    }
    spell_entry, spell_rect = layout.spell_rows[0] if layout.spell_rows else (None, None)
    if spell_rect is not None:
        assert input_module.handle_create_click(
            centered(spell_rect), draft, layout=layout
        ) == {
            "type": "ui", "action": "create_toggle_spell",
            "spell_id": spell_entry["id"],
        }

    assert input_module.handle_create_click(
        centered(layout.back_rect), draft, layout=layout
    ) == {"type": "ui", "action": "create_back"}
    assert input_module.handle_create_click(
        centered(layout.confirm_rect), draft, layout=layout
    ) == {"type": "create_character"}


def test_layout_rows_follow_role_ability_counts():
    warrior = make_draft("战士")
    mage = make_draft("法师")

    assert len(render.make_create_layout(warrior).skill_rows) == len(
        config.skills_for_role("战士")
    )
    assert len(render.make_create_layout(mage).skill_rows) == len(
        config.skills_for_role("法师")
    )
    assert len(render.make_create_layout(mage).spell_rows) == len(
        config.spells_for_role("法师")
    )


# ---- 等待房间三态 ----


def test_lobby_card_shows_creation_state_and_start_gate():
    lobby = {
        "type": "lobby",
        "capacity": 2,
        "started": False,
        "can_start": True,
        "seats": [
            {
                "seat": 1, "occupied": True, "ready": True,
                "name": "张三", "created": True, "has_save": False,
            },
            {
                "seat": 2, "occupied": True, "ready": True,
                "name": "李四", "created": False, "has_save": True,
            },
        ],
    }
    canvas = RecordingCanvas()

    layout = render.render_lobby(canvas, lobby, your_seat=1)

    text = texts_of(canvas)
    assert "角色：已创建" in text
    assert "角色：已恢复" in text
    # 两个座位都就绪 → Host 可以点开始。
    assert render.lobby_can_start(lobby) is True
    assert input_module.handle_lobby_click(
        centered(layout.start_rect), lobby, layout=layout, your_seat=1
    ) == {"type": "start"}

    # 有人还没创建 → 开始按钮不可点。
    lobby["seats"][1].update(created=False, has_save=False)
    assert render.lobby_creation_state(lobby["seats"][1]) == "待创建"
    assert render.lobby_can_start(lobby) is False
    assert input_module.handle_lobby_click(
        centered(layout.start_rect), lobby, layout=layout, your_seat=1
    ) is None


def test_pending_card_click_reopens_creation_page():
    lobby = {
        "type": "lobby",
        "capacity": 2,
        "started": False,
        "can_start": False,
        "seats": [
            {
                "seat": 1, "occupied": True, "ready": True,
                "name": "张三", "created": False, "has_save": False,
            },
            {
                "seat": 2, "occupied": False, "ready": False,
                "name": None, "created": False, "has_save": False,
            },
        ],
    }
    layout = render.make_lobby_layout(2)
    card = render.lobby_card_rect(0, layout)

    assert input_module.handle_lobby_click(
        centered(card), lobby, layout=layout, your_seat=1
    ) == {"type": "ui", "action": "open_creation"}


# ---- 控制器接线 ----


class FakeClient:
    def __init__(self):
        self.sent = []

    def send_intent(self, intent):
        self.sent.append({"type": "intent", "intent": intent})

    def send_ready(self, ready=True):
        self.sent.append({"type": "ready", "ready": ready})

    def send_start(self):
        self.sent.append({"type": "start"})

    def send_create_character(self, **payload):
        self.sent.append({"type": "create_character", **payload})

    def close(self):
        pass


def make_controller(seat=1, name="张三", **seat_overrides):
    controller = main_module.RemoteController(board.load_map("chapter1"))
    controller.seat = seat
    controller.client = FakeClient()
    seat_entry = {
        "seat": seat, "occupied": True, "ready": False,
        "name": name, "created": False, "has_save": False,
    }
    seat_entry.update(seat_overrides)
    controller.lobby_view = {
        "type": "lobby",
        "capacity": 2,
        "started": False,
        "can_start": False,
        "seats": [seat_entry],
    }
    return controller


def test_remote_controller_applies_creation_actions_locally():
    controller = make_controller()
    draft = main_module._creation_draft(controller, controller.lobby_view)

    controller.dispatch(
        {"type": "ui", "action": "create_adjust", "attribute": "力量", "delta": 1}
    )
    controller.dispatch(
        {"type": "ui", "action": "create_role", "role": "法师"}
    )

    assert draft.attributes["力量"] == 6
    assert draft.role == "法师"
    # 纯界面动作不发任何网络消息。
    assert controller.client.sent == []


def test_remote_controller_sends_create_character_payload():
    controller = make_controller()
    main_module._creation_draft(controller, controller.lobby_view)
    controller.creation_draft.attributes.update(
        config.ROLES["战士"]["default_attributes"]
    )

    controller.dispatch({"type": "create_character"})

    assert controller.client.sent == [
        {
            "type": "create_character",
            "role": "战士",
            "attributes": config.ROLES["战士"]["default_attributes"],
            "weapon": None,
            "skills": [],
            "spells": [],
        }
    ]


def test_create_character_with_unspent_points_only_warns():
    controller = make_controller()
    main_module._creation_draft(controller, controller.lobby_view)

    controller.dispatch({"type": "create_character"})

    assert controller.client.sent == []
    assert "点属性未分配" in controller.notice
    assert main_module._creation_draft(controller, controller.lobby_view) is not None


def test_character_created_hides_creation_page_and_marks_card():
    controller = make_controller()
    assert main_module._creation_draft(controller, controller.lobby_view) is not None

    controller.on_broadcast(
        {"type": "character_created", "seat": 1, "role": "战士", "name": "张三"}
    )

    entry = controller.lobby_view["seats"][0]
    assert entry["created"] is True
    assert "角色已创建" in controller.notice
    assert main_module._creation_draft(controller, controller.lobby_view) is None


def test_character_created_updates_seat_role_for_card_art():
    """创建后必须把实际选职业写回大厅座位，竖卡才会换成立绘。"""
    controller = make_controller()

    controller.on_broadcast(
        {"type": "character_created", "seat": 1, "role": "法师", "name": "张三"}
    )

    entry = controller.lobby_view["seats"][0]
    assert entry["created"] is True
    # 大厅广播只在加入/准备时发，座位里的默认职业是战士，这里要变成法师。
    assert entry["role"] == "法师"


def test_back_closes_page_and_card_click_reopens_it():
    controller = make_controller()
    draft = main_module._creation_draft(controller, controller.lobby_view)
    draft.attributes["力量"] = 9

    controller.dispatch({"type": "ui", "action": "create_back"})
    assert main_module._creation_draft(controller, controller.lobby_view) is None

    controller.dispatch({"type": "ui", "action": "open_creation"})
    again = main_module._creation_draft(controller, controller.lobby_view)
    assert again is draft
    assert again.attributes["力量"] == 9


def test_creation_page_skipped_for_saved_seat_and_shown_for_nameless():
    saved = make_controller(has_save=True)
    assert main_module._creation_draft(saved, saved.lobby_view) is None

    # 没报名称的座位也用服务器同一个兜底名「玩家N」进创建页。
    nameless = make_controller(name=None)
    draft = main_module._creation_draft(nameless, nameless.lobby_view)
    assert draft is not None
    assert draft.name == "玩家1"


# ---- 与真实 Server / Client 的往返 ----


def wait_for(predicate, timeout=3.0):
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def test_remote_controller_creation_round_trip_with_real_server():
    """属性分配 → 职业 → 技能/法术 → 确认，经真实 Server 校验并广播。"""
    from game.net.server import Server

    server = Server(main_module.build_local_session("chapter1", 2), port=0).start()
    controller = main_module.RemoteController(board.load_map("chapter1"))
    try:
        controller.connect(("127.0.0.1", server.port), name="张三")
        assert wait_for(
            lambda: controller.seat == 1 and controller.lobby_view is not None
        )
        draft = main_module._creation_draft(controller, controller.lobby_view)
        assert draft is not None

        draft.select_role("游侠")
        draft.attributes.update(config.ROLES["游侠"]["default_attributes"])
        controller.dispatch(
            {"type": "ui", "action": "create_toggle_skill", "skill_id": "bandage"}
        )
        controller.dispatch({"type": "create_character"})

        assert wait_for(
            lambda: main_module._creation_draft(controller, controller.lobby_view)
            is None
        )
        player = server.session.players[0]
        assert (player.name, player.role, player.seat) == ("张三", "游侠", 1)
        assert player.weapon_name is None
        assert controller.lobby_view["seats"][0]["created"] is True
    finally:
        controller.close()
        server.stop()


# ---- run_ui 接线 ----


pygame = pytest.importorskip("pygame")


@pytest.fixture(autouse=True)
def dummy_video(monkeypatch):
    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")


def test_run_ui_click_plus_then_confirm_sends_create_character():
    controller = make_controller()
    draft = main_module._creation_draft(controller, controller.lobby_view)
    draft.attributes.update(config.ROLES["战士"]["default_attributes"])
    layout = render.make_create_layout(draft)
    minus, plus = layout.rows[0][1], layout.rows[0][2]
    confirm = layout.confirm_rect

    def click(rect):
        return [
            pygame.event.Event(
                pygame.MOUSEBUTTONDOWN, button=1, pos=centered(rect)
            )
        ]

    batches = iter([click(minus), click(plus), click(confirm),
                    [pygame.event.Event(pygame.QUIT)]])
    main_module.run_ui(controller, pump=lambda: next(batches, []), frames=6)

    # 减一点再加回来：点击确实改到了草稿，属性仍回到 16。
    assert draft.attributes["力量"] == 16
    sent = [item for item in controller.client.sent
            if item.get("type") == "create_character"]
    assert len(sent) == 1
    assert sent[0]["role"] == "战士"
    assert sent[0]["attributes"]["力量"] == 16
    assert sum(v - config.ATTRIBUTE_BASE for v in sent[0]["attributes"].values()) == 33
