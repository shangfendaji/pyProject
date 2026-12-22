"""输入处理：键盘/鼠标事件 → 玩家意图。

输入层只做「点击/按键 → GameSession.step 意图」的翻译，不校验移动力、地形
或阶段合法性（这些由状态机判定）；显然无意义的操作返回 None。
"""

from __future__ import annotations

from game import config
from game import session as session_module
from game.lobby import HOST_SEAT
from game.ui import popup as ui_popup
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


def _inside(rect, x, y):
    rx, ry, rw, rh = rect
    return rx <= x < rx + rw and ry <= y < ry + rh


def _player_position(player):
    """玩家的占格坐标；已撤离（evacuated）或缺坐标时返回 None。"""
    return render.player_tile(player)


def _move_intent(player, x, y, chapter_map=None, view=None):
    """点击地图点 → 相邻一格直接走；远程 → BFS 路径规划（允许跨过敌人/队友当中间格）。"""
    position = _player_position(player)
    if position is None:
        return None
    px, py = position
    if (px, py) == (x, y):
        return None
    if abs(x - px) + abs(y - py) == 1:
        return {"type": "move", "path": [[x, y]]}
    if chapter_map is None or view is None:
        return None
    path = _find_path((px, py), (x, y), chapter_map, view)
    if path is None:
        return None
    return {"type": "move", "path": path}


def _find_path(start, goal, chapter_map, view):
    """BFS 最短路径；活敌人和所有队友（含倒地）占格（GLOSSARY.md：实体独占一格），
    死敌人尸体格不占格可停留，goal 必须空。已撤离玩家不占格。"""
    cells = chapter_map.cells
    if start == goal:
        return None
    goal_cell = cells.get(goal)
    if goal_cell is None or goal_cell.terrain == session_module.config.TERRAIN_BLOCKED:
        return None
    # 只有活敌人占格（PR #62 spec：死敌人尸体格不占格）
    enemy_positions = {
        tuple(e.get("pos")) for e in view.get("enemies", [])
        if e.get("pos") and not e.get("down")
    }
    # 未撤离的队友（含倒地）都占格：GLOSSARY.md L50「一个实体（玩家或敌人）独占一格」
    # 倒地角色跳过行动但仍是实体，与 session._handle_move 保持一致。
    player_positions = {
        _player_position(p) for p in view.get("players", [])
    }
    player_positions.discard(None)
    player_positions.discard(start)
    occupied = enemy_positions | player_positions
    if goal in occupied:
        return None
    from collections import deque
    visited = {start: None}
    queue = deque([start])
    dirs = [(0, -1), (0, 1), (-1, 0), (1, 0)]
    while queue:
        cur = queue.popleft()
        if cur == goal:
            break
        for dx, dy in dirs:
            nxt = (cur[0] + dx, cur[1] + dy)
            if nxt in visited:
                continue
            cell = cells.get(nxt)
            if cell is None:
                continue
            if cell.terrain == session_module.config.TERRAIN_BLOCKED:
                continue
            visited[nxt] = cur
            queue.append(nxt)
    if goal not in visited:
        return None
    path = []
    cur = goal
    while cur != start:
        path.append([cur[0], cur[1]])
        cur = visited[cur]
    path.reverse()
    return path


def _player_action_intent(view, target_seat):
    current = render.current_player(view)
    if current is None or target_seat == current.get("seat"):
        return None
    target = render.player_by_seat(view, target_seat)
    if target is None or target.get("evacuated"):
        return None
    action = "revive" if target.get("downed") else "heal"
    return {"type": "action", "action": action, "target": target_seat}


def _enemy_at(tile, view):
    """地图格上的存活敌人（列表里第一个）；没有返回 None。"""
    for enemy in view.get("enemies", []):
        if enemy.get("down"):
            continue
        pos = enemy.get("pos")
        if pos is not None and (pos[0], pos[1]) == tile:
            return enemy
    return None


def _attack_reachable(current, enemy, chapter_map):
    """当前玩家能否攻击到该敌人（射程 + 视线，复用 render 的判定）。"""
    enemy_pos = enemy.get("pos")
    if enemy_pos is None:
        return False
    return render.can_reach_tile(current, chapter_map, (enemy_pos[0], enemy_pos[1]))


_ABILITY_KEYS = ("1", "2", "3", "4", "5", "6", "7", "8", "9")


def _nearest_enemy_index(player, enemies):
    """离玩家最近的敌人下标（曼哈顿距离）；射程与视线交给状态机校验。"""
    pos = player.get("pos")
    if pos is None:
        return None
    best, best_distance = None, None
    for index, enemy in enumerate(enemies):
        enemy_pos = enemy.get("pos")
        if enemy_pos is None:
            continue
        distance = abs(enemy_pos[0] - pos[0]) + abs(enemy_pos[1] - pos[1])
        if best_distance is None or distance < best_distance:
            best, best_distance = index, distance
    return best


def _neediest_ally(view):
    """HP 比例最低且未满血的队友（含自己）；没有可治疗目标时返回 None。"""
    best, best_ratio = None, None
    for player in view.get("players", []):
        if player.get("evacuated") or player.get("downed"):
            continue
        max_hp = player.get("max_hp") or 0
        hp = player.get("hp", 0)
        if max_hp <= 0 or hp >= max_hp:
            continue
        ratio = hp / max_hp
        if best_ratio is None or ratio < best_ratio:
            best, best_ratio = player.get("seat"), ratio
    return best


def _ability_intent(view, your_seat, index):
    """数字键 → 技能/法术意图；目标自动选定（最近敌人 / 缺血最多的队友）。"""
    player = None
    if your_seat is not None:
        player = render.player_by_seat(view, your_seat)
    if player is None:
        player = render.current_player(view)
    if player is None:
        return None

    abilities = render.player_abilities(player)
    if index >= len(abilities):
        return None
    action, entry = abilities[index]
    intent = {"type": "action", "action": action}
    intent[config.ABILITY_ACTIONS[action]["id_key"]] = entry["id"]

    if entry.get("target_self"):
        return intent
    if entry["kind"] == "damage":
        if view.get("phase") != session_module.PHASE_COMBAT:
            return None
        target = _nearest_enemy_index(player, view.get("enemies", []))
        if target is None:
            return None
        intent["target"] = target
        return intent

    target_seat = _neediest_ally(view)
    if target_seat is None:
        return None
    intent["target_seat"] = target_seat
    return intent


def handle_click(position, view, chapter_map, *, layout=None, your_seat=None):
    """鼠标点击 → 意图；点击未命中任何可操作目标时返回 None。

    给了 ``your_seat`` 且当前回合不是这张座位时，不产生任何意图。
    PHASE_OVER 结束页按钮不受 your_seat 限制（所有玩家都能点返回菜单/退出）。
    """
    if layout is None:
        layout = render.layout_for_view(chapter_map, view)
    x, y = position
    phase = view.get("phase")

    # 结束页两个按钮（render 把 rect 挂在 view 上）—— 不受 your_seat 限制
    if phase == session_module.PHASE_OVER:
        if _inside(view.get("_over_menu_rect", (0, 0, 0, 0)), x, y):
            return {"type": "over", "action": "to_menu"}
        if _inside(view.get("_over_quit_rect", (0, 0, 0, 0)), x, y):
            return {"type": "over", "action": "quit"}
        return None

    # 信息卡「▸ 属性」展开/收起：纯界面状态，任何玩家任何回合都能点。
    for index, player in enumerate(view.get("players", [])):
        if _inside(render.player_card_toggle_rect(index, layout), x, y):
            return {
                "type": "ui",
                "action": "toggle_card",
                "seat": player.get("seat"),
            }

    # 战斗/探索阶段：非当前座位玩家点地图不产生意图
    if your_seat is not None and view.get("current_seat") != your_seat:
        return None

    # 检定待确认：只允许点「结束回合」按钮放弃，其余点击不产生被拒的意图
    if view.get("pending_check"):
        if _inside(layout.end_turn_rect, x, y):
            return {"type": "end_turn"}
        return None

    # 结束回合按钮
    if _inside(layout.end_turn_rect, x, y):
        return {"type": "end_turn"}

    # 队伍面板：点卡片（非属性行）治疗 / 复活
    for index, player in enumerate(view.get("players", [])):
        if _inside(render.player_card_rect(index, layout), x, y):
            return _player_action_intent(view, player.get("seat"))

    # 敌人面板：[0, len(enemies)) 的行；与地图敌人格同一套可达性判定
    # （没有坐标的旧快照不做射程/视线过滤，保持面板行可直接点）
    if phase == session_module.PHASE_COMBAT:
        current = render.current_player(view)
        for enemy in view.get("enemies", []):
            index = enemy.get("index", 0)
            if not _inside(render.enemy_row_rect(index, layout), x, y):
                continue
            if enemy.get("down"):
                return None
            if enemy.get("pos") is not None and (
                current is None or not _attack_reachable(current, enemy, chapter_map)
            ):
                return None
            return {"type": "action", "action": "attack", "target": index}

    # 地图格子
    if (
        layout.map_x <= x < layout.map_x + layout.map_width
        and layout.map_y <= y < layout.map_y + layout.map_height
    ):
        current = render.current_player(view)
        if current is None:
            return None
        tile_x = (x - layout.map_x) // layout.tile_size
        tile_y = (y - layout.map_y) // layout.tile_size
        if chapter_map.cell_at(tile_x, tile_y) is None:
            return None
        if phase == session_module.PHASE_COMBAT:
            enemy = _enemy_at((tile_x, tile_y), view)
            if enemy is not None and _attack_reachable(current, enemy, chapter_map):
                return {
                    "type": "action",
                    "action": "attack",
                    "target": enemy.get("index", 0),
                }
            # 战斗阶段点空白格 → 移动（移动后不换人）
            return _move_intent(current, tile_x, tile_y, chapter_map, view)
        return _move_intent(current, tile_x, tile_y, chapter_map, view)

    return None


def handle_key(key, view, chapter_map, *, layout=None, your_seat=None):
    """键盘按键 → 意图；小写方向键 / WASD / e / enter。

    PHASE_OVER 结束页不受 your_seat 限制（所有玩家都能按 Esc/Enter）。
    """
    if not isinstance(key, str):
        return None
    if layout is None:
        layout = render.layout_for_view(chapter_map, view)
    key = key.lower()
    phase = view.get("phase")

    # 结束页：Esc = 退出，Enter = 返回主菜单 —— 不受 your_seat 限制
    if phase == session_module.PHASE_OVER:
        if key == "escape":
            return {"type": "over", "action": "quit"}
        if key in ("enter", "return"):
            return {"type": "over", "action": "to_menu"}
        return None

    # 战斗/探索阶段：非当前座位玩家按键不产生意图
    if your_seat is not None and view.get("current_seat") != your_seat:
        return None

    # v1.4 两段式检定中间态：Enter/空格确认掷骰，Esc 放弃（防死锁）。
    if view.get("pending_check"):
        if key in ("enter", "return", "space"):
            return {"type": "action", "action": "confirm_check"}
        if key == "escape":
            return {"type": "end_turn"}
        return None

    if key in ("enter", "return"):
        return {"type": "end_turn"}

    # v1.4：数字键施放技能/法术（序号与面板提示一致）
    if key in _ABILITY_KEYS:
        return _ability_intent(view, your_seat, _ABILITY_KEYS.index(key))
    if key == "e" and phase == session_module.PHASE_EXPLORE:
        current = render.current_player(view)
        if current is None:
            return None
        position = _player_position(current)
        if position is None:
            return None
        cell = chapter_map.cell_at(*position)
        # 撤离优先于调查：撤离点格 → evacuate，调查点格 → investigate；
        # 撤离点格永远不带调查点（GLOSSARY / yefan spec），判断顺序只是保险。
        if position in render.exit_tiles(chapter_map):
            return {"type": "action", "action": "evacuate"}
        if cell is not None and cell.event_id:
            return {"type": "action", "action": "investigate"}
        return None
    # 探索 + 战斗阶段都能移动（PR #59 v1.1.1 规则）
    if phase not in (session_module.PHASE_EXPLORE, session_module.PHASE_COMBAT):
        return None

    delta = DIRECTION_DELTAS.get(key) or KEY_DELTAS.get(key)
    if delta is None:
        return None
    current = render.current_player(view)
    if current is None:
        return None
    position = _player_position(current)
    if position is None:
        return None
    px, py = position
    target = (px + delta[0], py + delta[1])
    if chapter_map.cell_at(*target) is None:
        return None
    return _move_intent(current, target[0], target[1])


# ---- 大厅输入 ----


def handle_lobby_click(position, lobby, *, layout=None, your_seat=None):
    """大厅点击：准备/取消准备按钮 → ``{"type":"ready","ready":bool}``；
    Host（seat 1）在可开局时点开始按钮 → ``{"type":"start"}``。
    """
    if layout is None:
        layout = render.make_lobby_layout(render.lobby_capacity(lobby))
    x, y = position
    if _inside(layout.copy_rect, x, y):
        return {"type": "ui", "action": "copy_room"}
    # 底部只有一个居中按钮：Host 是「开始游戏」，其他人是「准备 / 取消」。
    if your_seat == HOST_SEAT:
        if _inside(layout.start_rect, x, y) and render.lobby_can_start(lobby):
            return {"type": "start"}
    elif _inside(layout.prepare_rect, x, y):
        seat = render.lobby_seat(lobby, your_seat)
        if seat is not None:
            return {"type": "ready", "ready": not seat.get("ready")}
    # 自己「待创建」的竖卡：点一下重新打开角色创建界面（「返回」后可再进来）。
    for index, entry in enumerate(lobby.get("seats", [])):
        if entry.get("seat") != your_seat:
            continue
        if render.lobby_creation_state(entry) != render.CREATION_PENDING:
            return None
        if _inside(render.lobby_card_rect(index, layout), x, y):
            return {"type": "ui", "action": "open_creation"}
        return None
    return None


# ---- 角色创建界面输入 ----


def handle_create_click(position, draft, *, layout=None):
    """角色创建界面的点击 → 纯界面动作 / 「提交创建」。

    只做「点在哪 → 哪个动作」的翻译，改草稿与发消息由控制器执行；
    属性 ± 的越界与点数不足由草稿自己拒绝（``CharacterDraft.adjust``）。
    """
    if layout is None:
        layout = render.make_create_layout(draft)
    x, y = position
    for attribute, minus_rect, plus_rect in layout.rows:
        if _inside(minus_rect, x, y):
            return {
                "type": "ui", "action": "create_adjust",
                "attribute": attribute, "delta": -1,
            }
        if _inside(plus_rect, x, y):
            return {
                "type": "ui", "action": "create_adjust",
                "attribute": attribute, "delta": 1,
            }
    for role, rect in layout.role_rects:
        if _inside(rect, x, y):
            return {"type": "ui", "action": "create_role", "role": role}
    for entry, rect in layout.skill_rows:
        if _inside(rect, x, y):
            return {
                "type": "ui", "action": "create_toggle_skill",
                "skill_id": entry["id"],
            }
    for entry, rect in layout.spell_rows:
        if _inside(rect, x, y):
            return {
                "type": "ui", "action": "create_toggle_spell",
                "spell_id": entry["id"],
            }
    if _inside(layout.back_rect, x, y):
        return {"type": "ui", "action": "create_back"}
    if _inside(layout.confirm_rect, x, y):
        return {"type": "create_character"}
    return None


# ---- 事件弹窗输入 ----


def handle_popup_click(position, popup, *, layout=None, your_seat=None):
    """事件弹窗点击：描述态触发者点「确定（掷骰）」，结果态所有人点「确定」。

    只翻译按钮点击；可点性由 `game.ui.popup.can_confirm / can_ack` 判定，
    真正的掷骰 / 关闭由控制器执行（单机走状态机，联机发消息）。
    """
    if not popup:
        return None
    if layout is None:
        layout = render.make_popup_layout(popup)
    x, y = position
    if not _inside(layout.button_rect, x, y):
        return None
    if popup.get("state") == ui_popup.POPUP_PROMPT:
        if not ui_popup.can_confirm(popup, your_seat):
            return None
        return {"type": "ui", "action": "event_confirm"}
    if popup.get("state") == ui_popup.POPUP_RESULT:
        return {"type": "ui", "action": "event_ack"}
    return None


def handle_popup_key(key, popup, *, your_seat=None):
    """Enter / 空格 = 点当前可用的弹窗按钮；其余按键不产生意图。"""
    if not isinstance(key, str) or not popup:
        return None
    if key.lower() not in ("enter", "return", "space"):
        return None
    if popup.get("state") == ui_popup.POPUP_RESULT:
        return {"type": "ui", "action": "event_ack"}
    if ui_popup.can_confirm(popup, your_seat):
        return {"type": "ui", "action": "event_confirm"}
    return None
