"""v1.4 两段式事件弹窗 UI 与单机同步（spec 3.2 / 3.4）。

覆盖：弹窗纯视图模型、渲染布局、点击/按键翻译、单机控制器的创建页与
「描述 → 掷骰 → 结果 → 确认」往返、F5 调试样例，以及 run_ui 的页面路由。
纯记录画布 + 真实状态机，不需要显示器；run_ui 用例用 dummy 视频驱动。
"""

import pytest

from game import main as main_module
from game import session as session_module
from game.board import Cell, load_map
from game.character import PlayerCharacter
from game.event import EventEngine
from game.session import GameSession
from game.ui import input as input_module
from game.ui import popup as ui_popup
from game.ui import render
from tests._helpers import FixedRng

CHECK_EVENT_ID = "E_004"   # 古老石碑：dc 12，感知检定


class RecordingCanvas:
    def __init__(self):
        self.rects = []
        self.texts = []
        self.cleared = []

    def clear(self, color):
        self.cleared.append(color)

    def rect(self, x, y, w, h, fill=None, outline=None):
        self.rects.append((x, y, w, h, fill, outline))

    def text(self, x, y, text, color, *, size=16):
        self.texts.append((text, x, y, size))

    def image(self, x, y, path, *, size=48, width=None, height=None):
        return False


def make_check_session(*rng_values, hp=5):
    """真实 E_004 石碑检定：玩家站在调查点上，rng 决定骰面。"""
    cells = {(x, y): Cell() for x in range(3) for y in range(3)}
    cells[(0, 0)] = Cell(event_id=CHECK_EVENT_ID)
    player = PlayerCharacter("玩家1", "战士", 1)
    player.hp = hp
    return GameSession(
        chapter_id="chapter1",
        cells=cells,
        players=[player],
        event_engine=EventEngine("chapter1", rng=FixedRng(*rng_values)),
    )


# ---- 纯视图模型 ----


def test_branches_from_definition_lists_four_rows():
    definition = EventEngine("chapter1").get(CHECK_EVENT_ID)
    branches = ui_popup.branches_from_definition(definition)

    assert [branch["label"] for branch in branches] == [
        "大成功", "成功", "失败", "大失败"
    ]
    assert branches[0]["text"] == ui_popup.CRITICAL_SUCCESS_TEXT
    assert branches[1]["text"] == definition["on_success"]["message"]
    assert branches[2]["text"] == definition["on_failure"]["message"]
    assert branches[3]["text"] == ui_popup.CRITICAL_FAILURE_TEXT


def test_roll_text_matches_spec_example():
    popup = ui_popup.result_popup(
        {
            "roll": {
                "die": "d20", "value": 15, "modifier": 2, "total": 17,
                "dc": 12, "attribute": "感知",
            }
        }
    )
    assert ui_popup.roll_text(popup) == "d20 = 15 + 感知 2 = 17"

    # 纯叙事事件没有骰点：不画大字。
    assert ui_popup.roll_text(ui_popup.result_popup({"roll": None})) == ""


def test_can_confirm_only_for_trigger_seat_but_single_player_is_local():
    popup = ui_popup.prompt_popup(
        {"event_id": "E", "title": "t", "trigger_seat": 2}
    )
    assert ui_popup.can_confirm(popup, 1) is False
    assert ui_popup.can_confirm(popup, 2) is True
    # 单机没有座位（your_seat=None）：本机玩家就是触发者。
    assert ui_popup.can_confirm(popup, None) is True
    assert ui_popup.can_ack(popup) is False


# ---- 渲染 ----


def test_render_prompt_popup_shows_description_and_four_rows():
    popup = ui_popup.prompt_popup(
        {
            "event_id": CHECK_EVENT_ID,
            "title": "古老石碑",
            "description": "石碑上刻着晦涩的符文。",
            "trigger_seat": 1,
        },
        EventEngine("chapter1").get(CHECK_EVENT_ID),
    )
    canvas = RecordingCanvas()

    layout = render.render_popup(canvas, popup, your_seat=1)

    texts = " ".join(text for text, *_ in canvas.texts)
    assert "古老石碑" in texts
    assert "石碑上刻着晦涩的符文。" in texts
    for label in ("大成功", "成功", "失败", "大失败"):
        assert label in texts
    assert "确定（掷骰）" in texts
    assert len(layout.branch_rows) == 4
    # 弹窗只是模态卡片：不清屏，卡片比窗口小（不全屏）。
    assert canvas.cleared == []
    cx, cy, cw, ch = layout.card_rect
    assert 0 < cw < layout.width and 0 < ch < layout.height
    assert cx > 0 and cy > 0


def test_render_result_popup_shows_big_roll_and_outcome():
    popup = ui_popup.result_popup(
        {
            "event_id": CHECK_EVENT_ID,
            "title": "古老石碑",
            "trigger_seat": 1,
            "roll": {
                "die": "d20", "value": 15, "modifier": 2, "total": 17,
                "dc": 12, "attribute": "感知",
            },
            "success": True,
            "outcome": "success",
            "outcome_label": "成功",
            "text": "你读懂了符文。",
        }
    )
    canvas = RecordingCanvas()

    render.render_popup(canvas, popup)

    texts = " ".join(text for text, *_ in canvas.texts)
    assert "d20 = 15 + 感知 2 = 17" in texts
    assert "成功" in texts and "你读懂了符文。" in texts
    assert "确定" in texts and "确定（掷骰）" not in texts
    # 结果态不排版四行结果表。
    assert all(label not in texts for label in ("大成功", "大失败"))


def make_event_session(event_id, hp=None):
    """单个调查点的最小对局：用于奖励 / 陷阱类事件的单段结果弹窗。"""
    cells = {(x, y): Cell() for x in range(3) for y in range(3)}
    cells[(0, 0)] = Cell(event_id=event_id)
    player = PlayerCharacter("玩家1", "战士", 1)
    if hp is not None:
        player.hp = hp
    return GameSession(
        chapter_id="chapter1",
        cells=cells,
        players=[player],
        event_engine=EventEngine("chapter1"),
    )


# ---- 非检定事件（奖励 / 陷阱）的单段结果弹窗 ----


def test_reward_event_opens_result_popup():
    session = make_event_session("E_001")

    broadcast = session.step({"type": "action", "action": "investigate"})

    popup = session.pending_result
    assert popup["event_id"] == "E_001"
    assert popup["title"] == "废弃营火"
    assert popup["outcome"] == "reward"
    assert popup["outcome_label"] == "奖励"
    assert popup["success"] is True
    assert popup["roll"] is None
    assert session.pending_check is None
    # 弹窗数据要跟着广播走，联机端才能同步看到。
    assert broadcast["pending_result"] == popup


def test_trap_event_opens_result_popup_with_damage_text():
    session = make_event_session("E_002")

    session.step({"type": "action", "action": "investigate"})

    popup = session.pending_result
    assert popup["outcome"] == "trap"
    assert popup["outcome_label"] == "陷阱"
    assert popup["success"] is False
    assert "3" in popup["text"]


def test_reward_popup_reports_applied_amount_when_hp_capped():
    """满血吃营火时名义数值会失真，弹窗改为只报实际恢复量。"""
    session = make_event_session("E_001")
    session.players[0].hp = session.players[0].max_hp

    session.step({"type": "action", "action": "investigate"})

    assert session.pending_result["text"] == "玩家1 实际恢复 0 点 HP"


def test_combat_event_opens_encounter_popup_and_enters_combat():
    """伏兵：调查即结算进战斗，同时弹「遭遇」弹窗并带上敌情摘要。"""
    chapter_map = load_map("chapter1")
    cells = {
        position: Cell(terrain=cell.terrain, markers=set(), event_id=None)
        for position, cell in chapter_map.cells.items()
    }
    cells[(1, 1)] = Cell(event_id="E_003")
    player = PlayerCharacter("玩家1", "战士", 1, x=1, y=1)
    session = GameSession(
        chapter_id="chapter1",
        cells=cells,
        players=[player],
        event_engine=EventEngine("chapter1"),
    )

    broadcast = session.step({"type": "action", "action": "investigate"})

    popup = session.pending_result
    assert popup["event_id"] == "E_003"
    assert popup["outcome"] == "combat"
    assert popup["outcome_label"] == "遭遇"
    assert popup["success"] is False
    assert popup["roll"] is None
    assert "杂兵×2" in popup["text"]
    assert "射手×1" in popup["text"]
    assert session.phase == session_module.PHASE_COMBAT
    assert broadcast["phase"] == session_module.PHASE_COMBAT
    assert broadcast["pending_result"] == popup


def test_ack_result_action_closes_popup_without_advancing_turn():
    """联机「确定」走 ack_result 意图：清弹窗但不推进回合（任何阶段可点）。"""
    session = make_event_session("E_001")
    session.step({"type": "action", "action": "investigate"})
    seat_before = session.current_seat

    broadcast = session.step({"type": "action", "action": "ack_result"})

    assert session.pending_result is None
    assert broadcast["pending_result"] is None
    assert session.current_seat == seat_before


def test_check_event_still_waits_for_confirm_without_result_popup():
    session = make_check_session(15)

    session.step({"type": "action", "action": "investigate"})

    assert session.pending_check is not None
    assert session.pending_result is None


def test_clearing_result_popup_drops_it_from_broadcast():
    session = make_event_session("E_001")
    session.step({"type": "action", "action": "investigate"})

    session.clear_pending_result()

    assert session.pending_result is None
    assert session.snapshot()["pending_result"] is None



def test_every_mapped_event_illustration_exists():
    """登记了插图的事件，素材文件必须真实存在（防止改文件名后静默退回占位）。"""
    for event_id, filename in render.EVENT_IMAGE_FILES.items():
        path = render.event_image_path(event_id)
        assert path is not None, event_id
        assert path.endswith(filename)


def test_reward_result_popup_renders_label_without_roll():
    """奖励 / 陷阱弹窗没有骰点：只画结论标签与结果文字。"""
    popup = ui_popup.result_popup(
        {
            "event_id": "E_001",
            "title": "废弃营火",
            "roll": None,
            "success": True,
            "outcome": "reward",
            "outcome_label": "奖励",
            "text": "全队恢复 4 HP。",
        }
    )
    canvas = RecordingCanvas()

    render.render_popup(canvas, popup)

    texts = [text for text, *_ in canvas.texts]
    assert "奖励" in texts
    assert "全队恢复 4 HP。" in texts
    assert not any(text.startswith("d20") for text in texts)


class ImageCanvas(RecordingCanvas):
    """记录 image 调用并假装绘制成功的画布。"""

    def __init__(self):
        super().__init__()
        self.images = []

    def image(self, x, y, path, *, size=48, width=None, height=None):
        self.images.append((x, y, path, size, width, height))
        return True


def test_prompt_popup_draws_stone_illustration_in_image_rect():
    popup = ui_popup.prompt_popup(
        {
            "event_id": CHECK_EVENT_ID,
            "title": "古老石碑",
            "description": "石碑上刻着晦涩的符文。",
            "trigger_seat": 1,
        },
        EventEngine("chapter1").get(CHECK_EVENT_ID),
    )
    canvas = ImageCanvas()

    layout = render.render_popup(canvas, popup, your_seat=1)

    assert len(canvas.images) == 1
    x, y, path, _size, width, height = canvas.images[0]
    assert path.endswith("event_stone.png")
    # 插图铺满图片区，按 3:1 的图片区尺寸绘制（不拉伸变形）。
    assert (x, y) == layout.image_rect[:2]
    assert (width, height) == (layout.image_rect[2], layout.image_rect[3])
    assert abs(width / height - 3.0) < 0.1
    # 画了图就不再画占位文字。
    assert "事件插图" not in " ".join(text for text, *_ in canvas.texts)


def test_result_popup_also_shows_same_illustration():
    popup = ui_popup.result_popup(
        {
            "event_id": CHECK_EVENT_ID,
            "title": "古老石碑",
            "trigger_seat": 1,
            "roll": None,
            "success": True,
            "outcome": "success",
            "outcome_label": "成功",
            "text": "你读懂了符文。",
        }
    )
    canvas = ImageCanvas()

    render.render_popup(canvas, popup)

    assert len(canvas.images) == 1
    assert canvas.images[0][2].endswith("event_stone.png")


def test_popup_without_illustration_keeps_placeholder():
    popup = ui_popup.prompt_popup({"event_id": "E_UNKNOWN", "trigger_seat": 1})
    canvas = ImageCanvas()

    render.render_popup(canvas, popup)

    assert canvas.images == []
    assert "事件插图" in " ".join(text for text, *_ in canvas.texts)


def test_popup_layout_keeps_rows_above_button():
    """图片区加高到 3:1 后，四行结果表不能压到按钮上。"""
    popup = ui_popup.prompt_popup(
        {"event_id": CHECK_EVENT_ID, "trigger_seat": 1},
        EventEngine("chapter1").get(CHECK_EVENT_ID),
    )
    layout = render.make_popup_layout(popup)

    last_row_bottom = max(
        rect[1] + rect[3] for _label, _text, rect in layout.branch_rows
    )
    assert last_row_bottom < layout.notice_y
    assert layout.notice_y < layout.button_rect[1]


# ---- 输入 ----


def _button_center(layout):
    bx, by, bw, bh = layout.button_rect
    return (bx + bw // 2, by + bh // 2)


def test_prompt_click_requires_trigger_seat():
    popup = ui_popup.prompt_popup(
        {"event_id": "E", "title": "t", "trigger_seat": 2}
    )
    layout = render.make_popup_layout(popup)
    click = _button_center(layout)

    assert input_module.handle_popup_click(
        click, popup, layout=layout, your_seat=1
    ) is None
    assert input_module.handle_popup_click(
        click, popup, layout=layout, your_seat=2
    ) == {"type": "ui", "action": "event_confirm"}
    # 单机（无座位）可点。
    assert input_module.handle_popup_click(
        click, popup, layout=layout
    ) == {"type": "ui", "action": "event_confirm"}
    # 按钮外不产生意图。
    assert input_module.handle_popup_click(
        (0, 0), popup, layout=layout, your_seat=2
    ) is None


def test_result_click_and_enter_ack():
    popup = ui_popup.result_popup({"event_id": "E", "title": "t"})
    layout = render.make_popup_layout(popup)

    assert input_module.handle_popup_click(
        _button_center(layout), popup, layout=layout
    ) == {"type": "ui", "action": "event_ack"}
    assert input_module.handle_popup_key(
        "enter", popup
    ) == {"type": "ui", "action": "event_ack"}
    assert input_module.handle_popup_key("space", popup) == {
        "type": "ui", "action": "event_ack"
    }
    assert input_module.handle_popup_key("q", popup) is None


# ---- 状态机：结果态数据 ----


def test_confirm_check_exposes_result_for_popup():
    game = make_check_session(15)
    game.step({"type": "action", "action": "investigate"})
    assert game.pending_result is None      # 描述态还没有结果

    game.step({"type": "action", "action": "confirm_check"})

    result = game.pending_result
    assert result["event_id"] == CHECK_EVENT_ID
    assert result["trigger_seat"] == 1
    assert result["roll"] == {
        "die": "d20",
        "value": 15,
        "modifier": -1,       # 战士感知 8 → 调整 -1
        "total": 14,
        "dc": 12,
        "attribute": "感知",
    }
    assert result["success"] is True
    assert result["outcome"] == "success"
    assert result["outcome_label"] == "成功"

    game.clear_pending_result()
    assert game.pending_result is None


def test_event_result_carries_success_and_attribute():
    engine = EventEngine("chapter1", rng=FixedRng(15))
    player = PlayerCharacter("玩家1", "战士", 1)

    result = engine.run(CHECK_EVENT_ID, trigger=player, party=[player])

    assert result.success is True
    assert result.attribute == "感知"


# ---- 单机控制器：弹窗往返 ----


def test_local_controller_two_stage_popup_round_trip():
    chapter_map = load_map("chapter1")
    game = make_check_session(15)
    controller = main_module.LocalController(game, chapter_map)

    controller.dispatch({"type": "action", "action": "investigate"})
    assert controller.popup["state"] == ui_popup.POPUP_PROMPT
    assert controller.popup["title"] == "古老石碑"
    assert len(controller.popup["branches"]) == 4

    controller.dispatch({"type": "ui", "action": "event_confirm"})
    assert controller.popup["state"] == ui_popup.POPUP_RESULT
    assert controller.popup["roll"]["total"] == 14
    assert controller.popup["outcome_label"] == "成功"

    controller.dispatch({"type": "ui", "action": "event_ack"})
    assert controller.popup is None
    assert game.pending_result is None


def test_esc_cancels_prompt_without_leaving_check():
    chapter_map = load_map("chapter1")
    game = make_check_session(15)
    controller = main_module.LocalController(game, chapter_map)
    controller.dispatch({"type": "action", "action": "investigate"})
    assert controller.popup["state"] == ui_popup.POPUP_PROMPT

    # Esc = 放弃检定（与对局里的既有规则一致），弹窗收起、不留下结果。
    controller.dispatch({"type": "ui", "action": "event_cancel"})

    assert controller.popup is None
    assert game.pending_check is None and game.pending_result is None


def test_esc_only_closes_demo_popup():
    chapter_map = load_map("chapter1")
    game = make_check_session(15)
    controller = main_module.LocalController(game, chapter_map)
    controller.open_debug_popup()

    controller.dispatch({"type": "ui", "action": "event_cancel"})

    assert controller.popup is None
    # 样例弹窗不碰状态机。
    assert game.pending_check is None and game.pending_result is None


def test_f5_demo_popup_walks_both_stages():
    chapter_map = load_map("chapter1")
    game = make_check_session(15)
    controller = main_module.LocalController(game, chapter_map)

    controller.open_debug_popup()
    assert controller.popup["state"] == ui_popup.POPUP_PROMPT
    assert len(controller.popup["branches"]) == 4

    controller.dispatch({"type": "ui", "action": "event_confirm"})
    assert controller.popup["state"] == ui_popup.POPUP_RESULT
    assert controller.popup["roll"]["total"] == 17
    assert controller.popup["outcome_label"] == "成功"

    controller.dispatch({"type": "ui", "action": "event_ack"})
    assert controller.popup is None
    # 样例弹窗不碰状态机：没有留下待确认/结果数据。
    assert game.pending_check is None and game.pending_result is None


# ---- 单机控制器：角色创建页 ----


def test_local_controller_creation_replaces_seat_one_character():
    chapter_map = load_map("chapter1")
    game = main_module.build_local_session("chapter1", 2, chapter_map=chapter_map)
    controller = main_module.LocalController(
        game, chapter_map, create_character=True
    )
    assert controller.creation_active

    # 33 点分配到力量/敏捷/体质三格，再选法师。
    for attribute in ("力量", "敏捷", "体质"):
        for _ in range(11):
            controller.dispatch(
                {
                    "type": "ui",
                    "action": "create_adjust",
                    "attribute": attribute,
                    "delta": 1,
                }
            )
    controller.dispatch({"type": "ui", "action": "create_role", "role": "法师"})
    controller.dispatch({"type": "create_character"})

    assert not controller.creation_active
    player = game.players[0]
    assert player.role == "法师"
    assert player.attributes["力量"] == 16
    # 首回合移动力按新角色同步，名称沿用原角色。
    assert game.move_points[player.seat] == player.move
    assert player.name == "玩家1"
    assert controller.view["players"][0]["role"] == "法师"


def test_local_controller_create_back_skips_creation():
    chapter_map = load_map("chapter1")
    game = main_module.build_local_session("chapter1", 1, chapter_map=chapter_map)
    controller = main_module.LocalController(
        game, chapter_map, create_character=True
    )

    controller.dispatch({"type": "ui", "action": "create_back"})

    assert not controller.creation_active
    assert game.players[0].role == "战士"      # 默认角色原样进图


# ---- run_ui 页面路由（dummy 视频驱动）----


@pytest.fixture(autouse=True)
def dummy_video(monkeypatch):
    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")


def scripted_pump(batches):
    iterator = iter(batches)
    return lambda: next(iterator, [])


def test_run_ui_creation_page_swallows_game_input():
    pygame = pytest.importorskip("pygame")
    chapter_map = load_map("chapter1")
    game = main_module.build_local_session("chapter1", 1, chapter_map=chapter_map)
    controller = main_module.LocalController(
        game, chapter_map, create_character=True
    )
    start = (game.players[0].x, game.players[0].y)
    pump = scripted_pump(
        [
            [pygame.event.Event(pygame.KEYDOWN, key=pygame.K_d)],
            [pygame.event.Event(pygame.QUIT)],
        ]
    )

    main_module.run_ui(controller, pump=pump, frames=6)

    # 创建页还在：移动键不会传给状态机。
    assert controller.creation_active
    assert (game.players[0].x, game.players[0].y) == start


def test_run_ui_click_confirm_creation_enters_game():
    pygame = pytest.importorskip("pygame")
    chapter_map = load_map("chapter1")
    game = main_module.build_local_session("chapter1", 1, chapter_map=chapter_map)
    controller = main_module.LocalController(
        game, chapter_map, create_character=True
    )
    draft = controller.creation_draft
    for attribute in ("力量", "敏捷", "体质"):
        for _ in range(11):
            draft.adjust(attribute, 1)
    layout = render.make_create_layout(draft)
    click = (layout.confirm_rect[0] + 10, layout.confirm_rect[1] + 10)
    pump = scripted_pump(
        [
            [pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=click)],
            [pygame.event.Event(pygame.QUIT)],
        ]
    )

    main_module.run_ui(controller, pump=pump, frames=6)

    assert not controller.creation_active
    assert controller.view["players"][0]["role"] == "战士"


def test_run_ui_popup_confirm_then_ack_closes():
    pygame = pytest.importorskip("pygame")
    chapter_map = load_map("chapter1")
    game = make_check_session(15)
    controller = main_module.LocalController(game, chapter_map)
    controller.dispatch({"type": "action", "action": "investigate"})
    assert controller.popup["state"] == ui_popup.POPUP_PROMPT

    enter = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RETURN)
    pump = scripted_pump([[enter], [enter], [pygame.event.Event(pygame.QUIT)]])

    main_module.run_ui(controller, pump=pump, frames=8)

    assert controller.popup is None
    assert game.pending_check is None and game.pending_result is None
    assert CHECK_EVENT_ID in game.consumed_events


def test_run_ui_popup_escape_does_not_quit():
    pygame = pytest.importorskip("pygame")
    chapter_map = load_map("chapter1")
    game = make_check_session(15)
    controller = main_module.LocalController(game, chapter_map)
    controller.dispatch({"type": "action", "action": "investigate"})

    esc = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE)
    # 第二、三帧给空事件：Esc 若结束主循环，弹窗不会被收起。
    pump = scripted_pump([[esc], [], []])

    main_module.run_ui(controller, pump=pump, frames=3)

    assert controller.popup is None
    assert game.pending_check is None
