"""输入处理：键盘/鼠标事件 → 玩家意图。

输入层只做「点击/按键 → GameSession.step 意图」的翻译，不校验移动力、地形
或阶段合法性（这些由状态机判定）；显然无意义的操作返回 None。
"""

from __future__ import annotations

from game import session as session_module
from game.ui import render

DIRECTION_DELTAS = {
    "up": (0, -1),
    "down": (0, 1),
    "left": (-1, 0),
    "right": (1, 0),
}

KEY_DELTAS = {
    "w": (0, -1),
    "s": (0, 1),
    "a": (-1, 0),
    "d": (1, 0),
}


def _current_player(view):
    current_seat = view.get("current_seat")
    for player in view.get("players", []):
        if player.get("seat") == current_seat:
            return player
    return None


def _inside(rect, x, y):
    rx, ry, rw, rh = rect
    return rx <= x < rx + rw and ry <= y < ry + rh


def _move_intent(player, x, y):
    px, py = player.get("pos", [0, 0])
    if abs(x - px) + abs(y - py) != 1:
        return None
    return {"type": "move", "path": [[x, y]]}


def _player_action_intent(view, target_seat):
    current = _current_player(view)
    if current is None or target_seat == current.get("seat"):
        return None
    target = next(
        (
            player
            for player in view.get("players", [])
            if player.get("seat") == target_seat
        ),
        None,
    )
    if target is None:
        return None
    action = "revive" if target.get("downed") else "heal"
    return {"type": "action", "action": action, "target": target_seat}


def handle_click(position, view, chapter_map, *, layout=None):
    """鼠标点击 → 意图；点击未命中任何可操作目标时返回 None。"""
    if layout is None:
        layout = render.make_layout(chapter_map)
    x, y = position
    phase = view.get("phase")
    if phase == session_module.PHASE_OVER:
        return None

    # 结束回合按钮
    if _inside(layout.end_turn_rect, x, y):
        return {"type": "end_turn"}

    # 敌人面板：[0, len(enemies)) 的行
    for enemy in view.get("enemies", []):
        index = enemy.get("index", 0)
        if phase == session_module.PHASE_COMBAT and _inside(
            render.enemy_row_rect(index, layout), x, y
        ):
            return {"type": "action", "action": "attack", "target": index}

    # 队伍面板：点击队友治疗 / 复活
    for index, player in enumerate(view.get("players", [])):
        row_y = layout.player_rows_y + index * layout.player_row_height
        row_rect = (
            layout.panel_x,
            row_y,
            layout.panel_width,
            layout.player_row_height,
        )
        if _inside(row_rect, x, y):
            return _player_action_intent(view, player.get("seat"))

    # 地图格子
    if (
        phase == session_module.PHASE_EXPLORE
        and layout.map_x <= x < layout.map_x + layout.map_width
        and layout.map_y <= y < layout.map_y + layout.map_height
    ):
        current = _current_player(view)
        if current is None:
            return None
        tile_x = (x - layout.map_x) // layout.tile_size
        tile_y = (y - layout.map_y) // layout.tile_size
        if chapter_map.cell_at(tile_x, tile_y) is None:
            return None
        return _move_intent(current, tile_x, tile_y)

    return None


def handle_key(key, view, chapter_map, *, layout=None):
    """键盘按键 → 意图；小写方向键 / WASD / e / enter。"""
    if not isinstance(key, str):
        return None
    if layout is None:
        layout = render.make_layout(chapter_map)
    key = key.lower()
    phase = view.get("phase")
    if phase == session_module.PHASE_OVER:
        return None

    if key in ("enter", "return"):
        return {"type": "end_turn"}
    if key == "e" and phase == session_module.PHASE_EXPLORE:
        return {"type": "action", "action": "investigate"}
    if phase != session_module.PHASE_EXPLORE:
        return None

    delta = DIRECTION_DELTAS.get(key) or KEY_DELTAS.get(key)
    if delta is None:
        return None
    current = _current_player(view)
    if current is None:
        return None
    px, py = current.get("pos", [0, 0])
    target = (px + delta[0], py + delta[1])
    if chapter_map.cell_at(*target) is None:
        return None
    return {"type": "move", "path": [[target[0], target[1]]]}
