"""v1.1 敌人占格、螺旋出场、目标选择、射程校验与寻路移动的集成测试。"""

from dataclasses import replace

import pytest

from game import config
from game.board import Cell, load_map
from game.character import PlayerCharacter
from game.combat import CombatError, CombatResolver
from game.enemy import choose_target, pathfind
from game.event import EventEngine, EventResult
from game.session import (
    PHASE_COMBAT,
    PHASE_EXPLORE,
    PHASE_OVER,
    SIDE_PLAYERS,
    EnemyState,
    GameSession,
    SessionError,
    OUTCOME_WIN,
)

BLOCKED = config.TERRAIN_BLOCKED
DIFFICULT = config.TERRAIN_DIFFICULT


class ScriptedRng:
    """按给定序列返回 randint，并记录每次请求的范围。"""

    def __init__(self, values=()):
        self.values = list(values)
        self.calls = []

    def randint(self, a, b):
        self.calls.append((a, b))
        if not self.values:
            raise AssertionError(f"随机序列已耗尽，仍然请求 randint({a}, {b})")
        value = self.values.pop(0)
        assert a <= value <= b
        return value


class RecordingResolver:
    """只记录调用、不结算伤害的 resolver，用于单独观察移动编排。"""

    def __init__(self):
        self.calls = []

    def resolve(self, action, actor, target):
        self.calls.append((action, actor, target))
        return {"log": ["stub"]}


class SpawnEngine:
    def __init__(self, entries):
        self.entries = list(entries)
        self.calls = 0

    def run(self, event_id, *, trigger=None, party=None, consumed=None):
        self.calls += 1
        return EventResult(
            event_id=event_id,
            title="遭遇",
            kind="combat",
            spawn_request={"enemies": list(self.entries)},
        )


def grid(width, height):
    return {(x, y): Cell() for x in range(width) for y in range(height)}


def block(cells, *positions):
    for position in positions:
        old = cells[position]
        cells[position] = replace(old, terrain=BLOCKED)


def player(seat=1, x=0, y=0, *, role="战士", weapon="长剑", hp=None, name=None):
    return PlayerCharacter(
        name or f"玩家{seat}", role, seat, weapon=weapon, hp=hp, x=x, y=y
    )


def enemy(name, x, y, *, hp=None, move_points=0):
    stats = config.ENEMIES[name]
    return EnemyState(
        name=name,
        hp=stats["hp"] if hp is None else hp,
        max_hp=stats["hp"],
        boss=bool(stats.get("boss", False)),
        x=x,
        y=y,
        move_points=move_points,
    )


def start_encounter(cells, players, entries, *, origin=None, resolver=None):
    """把 origin 设为调查点并走公开 investigate 入口。"""
    if origin is None:
        origin = (players[0].x, players[0].y)
    old = cells.get(origin) or Cell()
    cells[origin] = replace(old, event_id="ambush")
    engine = SpawnEngine(entries)
    session = GameSession(
        "chapter1", cells, players, event_engine=engine, resolver=resolver
    )
    opening = session.step({"type": "action", "action": "investigate"})
    return session, opening


def combat_session(cells, players, enemies, resolver):
    """直接准备玩家侧的战斗局面；用于观察一次真实 end_turn 的敌人回合。"""
    session = GameSession("chapter1", cells, players, resolver=resolver)
    session.phase = PHASE_COMBAT
    session.enemies = list(enemies)
    session.active_side = SIDE_PLAYERS
    session.move_points.clear()
    return session


# ---- 螺旋出场 ----


def test_chapter1_e003_places_three_enemies_on_distinct_spiral_cells():
    cells = dict(load_map("chapter1").cells)
    hero = player(seat=1, x=8, y=6)
    rng = ScriptedRng()
    resolver = CombatResolver(rng)
    session = GameSession(
        "chapter1",
        cells,
        [hero],
        event_engine=EventEngine("chapter1"),
        resolver=resolver,
    )

    opening = session.step({"type": "action", "action": "investigate"})

    assert opening["phase"] == PHASE_COMBAT
    assert "进入战斗阶段" in opening["log"]
    assert [(e.name, e.x, e.y) for e in session.enemies] == [
        ("杂兵", 8, 5),
        ("杂兵", 9, 6),
        ("射手", 8, 7),
    ]
    positions = [(e.x, e.y) for e in session.enemies]
    assert len(set(positions)) == 3
    assert all(cells[pos].terrain != BLOCKED for pos in positions)
    assert all(abs(e.x - 8) + abs(e.y - 6) == 1 for e in session.enemies)
    assert [e["pos"] for e in opening["enemies"]] == [[8, 5], [9, 6], [8, 7]]
    assert [e["range"] for e in opening["enemies"]] == [1, 1, 3]
    assert [e["move_points"] for e in opening["enemies"]] == [3, 3, 3]
    assert rng.calls == []
    assert resolver.cells is session.cells


def test_spiral_order_starts_above_then_clockwise_and_only_uses_free_passable_cells():
    cells = grid(5, 5)
    hero = player(seat=1, x=2, y=2)
    entries = ["杂兵", "杂兵", "射手", "Boss"]

    session, opening = start_encounter(cells, [hero], entries)

    assert opening["phase"] == PHASE_COMBAT
    assert [(e.x, e.y) for e in session.enemies] == [(2, 1), (3, 2), (2, 3), (1, 2)]
    assert [e.boss for e in session.enemies] == [False, False, False, True]


def test_spiral_skips_blocked_cells_occupied_players_and_previous_enemies():
    cells = grid(5, 5)
    block(cells, (2, 1), (4, 2))
    hero = player(seat=1, x=2, y=2)
    ally = player(seat=2, x=3, y=2)

    session, _ = start_encounter(cells, [hero, ally], ["杂兵", "射手"])

    # ring1：上(阻挡)→右(队友)→下(空)→左(空)；下一次从 ring1 左格继续。
    assert [(e.name, e.x, e.y) for e in session.enemies] == [
        ("杂兵", 2, 3),
        ("射手", 1, 2),
    ]
    positions = [(e.x, e.y) for e in session.enemies]
    assert len(set(positions)) == 2
    assert not set(positions) & {(2, 1), (3, 2), (4, 2), (2, 2)}


def test_spiral_may_place_enemy_on_passable_difficult_terrain():
    cells = grid(5, 5)
    cells[(2, 1)] = Cell(terrain=DIFFICULT)
    hero = player(seat=1, x=2, y=2)

    session, _ = start_encounter(cells, [hero], ["杂兵"])

    assert (session.enemies[0].x, session.enemies[0].y) == (2, 1)
    assert cells[(2, 1)].terrain == DIFFICULT


def test_insufficient_space_places_only_enemies_that_fit_and_logs_shortage():
    cells = grid(2, 1)
    hero = player(seat=1, x=0, y=0)

    session, opening = start_encounter(cells, [hero], ["杂兵", "杂兵", "射手"])

    assert opening["phase"] == PHASE_COMBAT
    assert [(e.name, e.x, e.y) for e in session.enemies] == [("杂兵", 1, 0)]
    assert any("空位不足" in line and "只生成 1" in line for line in opening["log"])
    assert len(opening["enemies"]) == 1


def test_no_free_cell_keeps_exploration_and_does_not_enter_empty_combat():
    cells = grid(1, 1)
    hero = player(seat=1, x=0, y=0)

    session, opening = start_encounter(cells, [hero], ["杂兵"])

    assert session.phase == PHASE_EXPLORE
    assert session.enemies == []
    assert any("空位不足" in line for line in opening["log"])
    assert "进入战斗阶段" not in opening["log"]
    assert opening["phase"] == PHASE_EXPLORE
    assert session.current_seat == hero.seat
    assert session.move_points == {hero.seat: hero.move}


def test_boss_fixed_position_is_used_instead_of_the_next_spiral_cell():
    cells = grid(5, 5)
    hero = player(seat=1, x=0, y=0)
    entries = ["杂兵", {"name": "Boss", "position": [3, 1]}]

    session, opening = start_encounter(cells, [hero], entries)

    assert opening["phase"] == PHASE_COMBAT
    assert [(e.name, e.x, e.y) for e in session.enemies] == [
        ("杂兵", 1, 0),
        ("Boss", 3, 1),
    ]
    assert [e["pos"] for e in opening["enemies"]] == [[1, 0], [3, 1]]
    assert session.enemies[1].boss is True
    assert session.enemies[0].boss is False


def test_boss_fixed_position_accepts_tuple_coordinates():
    cells = grid(5, 5)
    hero = player(seat=1, x=0, y=0)

    session, _ = start_encounter(
        cells, [hero], [{"name": "Boss", "position": (3, 1)}]
    )

    assert (session.enemies[0].x, session.enemies[0].y) == (3, 1)


def test_boss_fixed_position_occupied_by_player_falls_back_to_nearby_free_cell():
    cells = grid(4, 4)
    hero = player(seat=1, x=0, y=0)

    session, opening = start_encounter(
        cells, [hero], [{"name": "Boss", "position": [0, 0]}]
    )

    assert opening["phase"] == PHASE_COMBAT
    assert [(e.x, e.y) for e in session.enemies] == [(1, 0)]
    assert any("已被占据" in line and "回退" in line for line in opening["log"])


def test_boss_fixed_position_occupied_by_previous_enemy_falls_back_to_spiral():
    cells = grid(4, 4)
    hero = player(seat=1, x=0, y=0)
    entries = ["杂兵", {"name": "Boss", "position": [1, 0]}]

    session, opening = start_encounter(cells, [hero], entries)

    assert [(e.name, e.x, e.y) for e in session.enemies] == [
        ("杂兵", 1, 0),
        ("Boss", 0, 1),
    ]
    assert any("回退" in line for line in opening["log"])


@pytest.mark.parametrize("position", [[9, 9], [-1, 0]])
def test_boss_fixed_position_out_of_bounds_is_rejected(position):
    cells = grid(5, 5)
    hero = player(seat=1, x=0, y=0)

    with pytest.raises(SessionError, match="越界"):
        start_encounter(cells, [hero], [{"name": "Boss", "position": position}])


def test_boss_fixed_position_on_blocked_terrain_is_rejected():
    cells = grid(5, 5)
    block(cells, (3, 1))
    hero = player(seat=1, x=0, y=0)

    with pytest.raises(SessionError, match="阻挡地形"):
        start_encounter(cells, [hero], [{"name": "Boss", "position": [3, 1]}])


@pytest.mark.parametrize("position", [[1], [1, 2, 3], ["1", 0], [True, 0], "1,0"])
def test_boss_fixed_position_malformed_is_rejected(position):
    cells = grid(5, 5)
    hero = player(seat=1, x=0, y=0)

    with pytest.raises(SessionError, match="位置格式错误"):
        start_encounter(cells, [hero], [{"name": "Boss", "position": position}])


def test_ordinary_enemy_without_position_object_is_equivalent_to_a_name():
    cells = grid(5, 5)
    hero = player(seat=1, x=2, y=2)

    session, opening = start_encounter(
        cells, [hero], [{"name": "杂兵"}, {"name": "射手"}, {"name": "Boss"}]
    )

    assert opening["phase"] == PHASE_COMBAT
    assert [(e.name, e.x, e.y) for e in session.enemies] == [
        ("杂兵", 2, 1),
        ("射手", 3, 2),
        ("Boss", 2, 3),
    ]


@pytest.mark.parametrize("position", [[1, 0], None])
def test_ordinary_enemy_cannot_request_a_fixed_position(position):
    cells = grid(5, 5)
    hero = player(seat=1, x=0, y=0)

    with pytest.raises(SessionError, match="只有 Boss 可以指定出场坐标"):
        start_encounter(cells, [hero], [{"name": "射手", "position": position}])
    assert hero.hp == hero.max_hp


def test_unknown_enemy_name_is_rejected():
    cells = grid(3, 3)
    hero = player(seat=1, x=0, y=0)

    with pytest.raises(SessionError, match="未知敌人"):
        start_encounter(cells, [hero], ["巨龙"])


# ---- 地图上的目标选择 ----


def test_choose_target_filters_by_range_and_sight_then_distance_hp_seat():
    cells = grid(7, 7)
    block(cells, (4, 3))
    archer = enemy("射手", 3, 3)
    out_of_range = player(seat=1, x=0, y=0, hp=1)
    tie_high_hp = player(seat=2, x=4, y=4, hp=5)
    hidden_by_wall = player(seat=3, x=5, y=3, hp=1)
    nearest_low_hp = player(seat=4, x=2, y=4, hp=2)
    farther_low_hp = player(seat=5, x=3, y=6, hp=1)
    players = [out_of_range, tie_high_hp, hidden_by_wall, nearest_low_hp, farther_low_hp]

    chosen = choose_target(archer, players, cells)

    assert chosen is nearest_low_hp
    assert out_of_range.hp == 1 and hidden_by_wall.hp == 1  # 不是按最低 HP 粗选


def test_choose_target_distance_comes_before_low_hp():
    cells = grid(5, 5)
    archer = enemy("射手", 0, 0)
    near_high = player(seat=2, x=1, y=0, hp=8)
    far_low = player(seat=1, x=2, y=0, hp=1)

    assert choose_target(archer, [far_low, near_high], cells) is near_high


def test_choose_target_equal_distance_uses_low_hp_then_seat():
    cells = grid(5, 5)
    archer = enemy("射手", 2, 2)
    top_far_hp = player(seat=1, x=2, y=0, hp=6)
    right_low_hp_low_seat = player(seat=2, x=4, y=2, hp=2)
    bottom_mid_hp = player(seat=3, x=2, y=4, hp=3)
    left_low_hp_high_seat = player(seat=4, x=0, y=2, hp=2)
    players = [top_far_hp, right_low_hp_low_seat, bottom_mid_hp, left_low_hp_high_seat]

    chosen = choose_target(archer, players, cells)

    assert chosen is right_low_hp_low_seat
    assert chosen.seat == 2 and chosen.hp == 2


def test_choose_target_ignores_hidden_out_of_range_and_down_players():
    cells = grid(5, 3)
    block(cells, (1, 1))
    archer = enemy("射手", 0, 0)
    hidden = player(seat=1, x=2, y=1, hp=1)
    out_of_range = player(seat=2, x=4, y=0, hp=1)
    downed = player(seat=3, x=1, y=0, hp=1)
    downed.take_damage(1)
    assert downed.down is True

    assert choose_target(archer, [hidden, out_of_range, downed], cells) is None


def test_choose_target_requires_line_of_sight_for_ranged_enemy_inside_range():
    cells = grid(5, 1)
    block(cells, (1, 0))
    archer = enemy("射手", 0, 0)
    hidden = player(seat=1, x=2, y=0, hp=1)

    # 距离 2 在射程 3 内，但直线中间格是阻挡地形。
    assert choose_target(archer, [hidden], cells) is None
    cells[(1, 0)] = Cell()
    assert choose_target(archer, [hidden], cells) is hidden


def test_choose_target_does_not_require_a_bfs_reachable_path():
    cells = grid(5, 5)
    hero = player(seat=1, x=2, y=2, hp=6)
    block(cells, (1, 2), (3, 2), (2, 1), (2, 3))
    archer = enemy("射手", 1, 1)

    assert pathfind(cells, (1, 1), (2, 2)) is None  # 玩家被阻挡格包围，走不到
    # 斜线 (1,1)→(2,2) 的格心连线不经过四邻阻挡格，且距离 2 在射程内。
    assert choose_target(archer, [hero], cells) is hero


# ---- 正式结算器的射程/视线校验 ----


def test_melee_out_of_range_is_rejected_without_consuming_randomness():
    cells = grid(4, 1)
    hero = player(seat=1, x=0, y=0, weapon="长剑")
    target = enemy("杂兵", 2, 0)
    rng = ScriptedRng()
    resolver = CombatResolver(rng, cells)

    with pytest.raises(CombatError, match="不在射程内"):
        resolver.resolve("attack", hero, target)

    assert rng.calls == []
    assert target.hp == 8


def test_melee_attack_succeeds_at_adjacent_range():
    cells = grid(4, 1)
    hero = player(seat=1, x=0, y=0, weapon="长剑")
    target = enemy("杂兵", 1, 0)
    rng = ScriptedRng([10, 4])
    resolver = CombatResolver(rng, cells)

    detail = resolver.resolve("attack", hero, target)

    assert target.hp == 1  # d20=10 + 3 ≥ AC10，伤害 4 + 力量3
    assert rng.calls == [(1, 20), (1, 6)]
    assert "命中" in detail["log"][0]


def test_ranged_attack_beyond_weapon_range_is_rejected_without_rolling():
    cells = grid(7, 2)
    ranger = player(seat=1, x=0, y=0, role="游侠", weapon="长弓")
    target = enemy("射手", 5, 0)
    rng = ScriptedRng()
    resolver = CombatResolver(rng, cells)

    with pytest.raises(CombatError, match="不在射程内"):
        resolver.resolve("attack", ranger, target)

    assert rng.calls == [] and target.hp == 6


def test_ranged_attack_inside_range_still_requires_clear_line_of_sight():
    cells = grid(5, 2)
    block(cells, (1, 0))
    ranger = player(seat=1, x=0, y=0, role="游侠", weapon="长弓")
    target = enemy("射手", 2, 0)
    rng = ScriptedRng()
    resolver = CombatResolver(rng, cells)

    with pytest.raises(CombatError, match="视线被阻挡"):
        resolver.resolve("attack", ranger, target)
    assert rng.calls == [] and target.hp == 6

    cells[(1, 0)] = Cell()
    rng.values[:] = [10, 4]
    detail = resolver.resolve("attack", ranger, target)
    assert target.hp == 2  # 命中修正 0+2=2，10+2 ≥ AC11；伤害 4+力量0
    assert rng.calls == [(1, 20), (1, 6)]
    assert "命中" in detail["log"][0]


def test_ranged_attack_at_exact_max_range_succeeds():
    cells = grid(5, 1)
    ranger = player(seat=1, x=0, y=0, role="游侠", weapon="长弓")
    target = enemy("射手", 4, 0)
    rng = ScriptedRng([20])
    resolver = CombatResolver(rng, cells)

    detail = resolver.resolve("attack", ranger, target)

    assert "暴击" in detail["log"][0]
    assert target.hp == 0  # 自然20必命中，暴击取满 6 + 力量1
    assert rng.calls == [(1, 20)]  # 暴击的满值伤害不消耗随机源


def test_enemy_resolver_skips_attack_when_no_player_in_range_or_los():
    archer = enemy("射手", 0, 0)
    behind_wall = player(seat=1, x=2, y=0, hp=10)
    cells = grid(5, 1)
    block(cells, (1, 0))
    rng = ScriptedRng()
    resolver = CombatResolver(rng, cells)

    detail = resolver.resolve("enemy_turn", archer, [behind_wall])
    assert "没有射程内且视线通畅的存活玩家" in detail["log"][0]
    assert behind_wall.hp == 10

    too_far = player(seat=2, x=4, y=0, hp=10)
    cells = grid(6, 1)
    resolver.bind_cells(cells)  # 换到无墙的新地图，此时距离 4 超过射程 3
    detail = resolver.resolve("enemy_turn", archer, [too_far])
    assert "没有射程内且视线通畅的存活玩家" in detail["log"][0]
    assert too_far.hp == 10 and rng.calls == []


def test_bind_cells_on_standalone_resolver_enables_range_validation():
    cells = grid(4, 1)
    hero = player(seat=1, x=0, y=0, weapon="长剑")
    target = enemy("杂兵", 2, 0)
    rng = ScriptedRng()
    resolver = CombatResolver(rng)
    assert resolver.cells is None

    resolver.bind_cells(cells)
    assert resolver.cells == cells
    with pytest.raises(CombatError, match="不在射程内"):
        resolver.resolve("attack", hero, target)
    assert rng.calls == [] and target.hp == 8

# ---- 敌人回合：移动、占位与攻击编排 ----


def test_enemy_turn_scripted_move_miss_then_player_counterattack_kills():
    cells = grid(6, 1)
    hero = player(seat=1, x=0, y=0, weapon="长剑")
    goblin = enemy("杂兵", 4, 0, hp=5, move_points=99)
    rng = ScriptedRng([1, 10, 4])
    session = combat_session(cells, [hero], [goblin], CombatResolver(rng))

    after_enemy = session.step({"type": "end_turn"})

    # 杂兵移动力3：4→3→2→1，停在相邻格；第一次攻击 d20=1 失手。
    assert (goblin.x, goblin.y) == (1, 0)
    assert goblin.move_points == 0
    assert hero.hp == hero.max_hp == 28
    assert rng.calls == [(1, 20)]
    assert after_enemy["phase"] == PHASE_COMBAT
    assert after_enemy["side"] == SIDE_PLAYERS
    assert after_enemy["current_seat"] == hero.seat
    assert after_enemy["enemies"][0]["pos"] == [1, 0]
    assert after_enemy["enemies"][0]["move_points"] == 0
    assert any("移动到 (1, 0)" in line for line in after_enemy["log"])

    victory = session.step({"type": "action", "action": "attack", "target": 0})

    # 第二次是玩家反击：d20=10+3 命中 AC10，伤害 d6=4+力量3=7 ≥ 剩余5。
    # v1.3: 清完杂兵回 EXPLORE 等待撤离。
    # 注意：combat_session() 手动注入 phase=enemies 绕过 _enter_combat，
    # 所以 spawn 推断不会触发 → boss_defeated 保持初始保守 False。
    assert victory["phase"] == PHASE_EXPLORE
    assert victory["outcome"] is None
    assert victory["boss_defeated"] is False
    assert session.enemies == []
    assert goblin.hp == 0 and goblin.down is True
    assert rng.calls == [(1, 20), (1, 20), (1, 6)]


def test_enemy_already_in_range_stays_put_resets_move_points_and_attacks():
    cells = grid(3, 1)
    hero = player(seat=1, x=0, y=0, weapon="长剑")
    goblin = enemy("杂兵", 1, 0, move_points=99)
    rng = ScriptedRng([20])
    session = combat_session(cells, [hero], [goblin], CombatResolver(rng))

    result = session.step({"type": "end_turn"})

    assert (goblin.x, goblin.y) == (1, 0)
    assert goblin.move_points == 3  # 回合开始按模板重置
    assert hero.hp == 22  # 自然20暴击，敌人伤害 d6 取满值6（敌人不加力量）
    assert rng.calls == [(1, 20)]  # 暴击取满不消耗第二颗骰
    assert not any("移动到" in line for line in result["log"])
    assert result["current_seat"] == hero.seat
    assert result["phase"] == PHASE_COMBAT


def test_enemy_moves_partially_around_wall_but_still_cannot_attack():
    cells = grid(5, 4)
    block(cells, (2, 0), (2, 1), (2, 2))
    hero = player(seat=1, x=4, y=1, weapon="长剑")
    archer = enemy("射手", 1, 1, move_points=99)
    rng = ScriptedRng()
    session = combat_session(cells, [hero], [archer], CombatResolver(rng))

    result = session.step({"type": "end_turn"})

    # 起始直线被墙挡，BFS 只能从下方缺口绕：走3步到(2,3)后力尽。
    assert (archer.x, archer.y) == (2, 3)
    assert archer.move_points == 0
    assert hero.hp == hero.max_hp == 28
    assert rng.calls == []  # 距玩家4格且射程3，没有可攻击目标，不掷骰
    assert any("移动到 (2, 3)" in line for line in result["log"])
    assert any("没有射程内且视线通畅" in line for line in result["log"])
    assert result["current_seat"] == hero.seat


def test_difficult_terrain_step_costs_two_move_points():
    cells = grid(5, 1)
    cells[(1, 0)] = Cell(terrain=DIFFICULT)
    hero = player(seat=1, x=4, y=0, weapon="长剑")
    archer = enemy("射手", 0, 0, move_points=99)
    resolver = RecordingResolver()
    session = combat_session(cells, [hero], [archer], resolver)

    result = session.step({"type": "end_turn"})

    # 移动力3：进入困难格(1,0)耗2，再进普通格(2,0)耗1，无法到(3,0)。
    assert (archer.x, archer.y) == (2, 0)
    assert archer.move_points == 0
    assert result["enemies"][0]["pos"] == [2, 0]
    assert [(action, actor.name) for action, actor, _ in resolver.calls] == [
        ("enemy_turn", "射手")
    ]


def test_downed_player_still_occupies_cell_and_blocks_enemy_pathing():
    cells = grid(4, 1)
    downed = player(seat=1, x=1, y=0, hp=1)
    downed.take_damage(1)
    alive = player(seat=2, x=3, y=0, weapon="长剑")
    goblin = enemy("杂兵", 0, 0, move_points=99)
    rng = ScriptedRng()
    resolver = CombatResolver(rng)
    session = combat_session(cells, [downed, alive], [goblin], resolver)

    result = session.step({"type": "end_turn"})

    assert downed.down is True and downed.hp == 0
    assert (goblin.x, goblin.y) == (0, 0)  # 不能越过倒地者所在的(1,0)
    assert goblin.move_points == 3
    assert alive.hp == alive.max_hp == 28
    assert rng.calls == []  # 没有相邻存活玩家，不攻击也不掷骰
    assert any("没有射程内且视线通畅" in line for line in result["log"])
    assert result["current_seat"] == alive.seat
    assert result["side"] == SIDE_PLAYERS


def test_other_enemy_cell_is_also_an_obstacle_during_enemy_movement():
    cells = grid(4, 1)
    hero = player(seat=1, x=3, y=0, weapon="长剑")
    front = enemy("杂兵", 0, 0, move_points=99)
    ally_enemy = enemy("杂兵", 2, 0, move_points=99)
    resolver = RecordingResolver()
    session = combat_session(cells, [hero], [front, ally_enemy], resolver)

    result = session.step({"type": "end_turn"})

    # 前方敌人尝试去(3,0)，但唯一走廊被另一敌人(2,0)占据且绕路不存在。
    assert (front.x, front.y) == (0, 0)
    assert (ally_enemy.x, ally_enemy.y) == (2, 0)
    assert front.move_points == 3 and ally_enemy.move_points == 3
    assert [actor.name for _, actor, _ in resolver.calls] == ["杂兵", "杂兵"]
    assert result["enemies"][0]["pos"] == [0, 0]
    assert result["enemies"][1]["pos"] == [2, 0]
    assert not any("移动到" in line for line in result["log"])


def test_snapshot_exposes_pos_range_and_move_points_including_legacy_no_coords():
    cells = grid(3, 3)
    hero = player(seat=1, x=0, y=0)
    session = GameSession("chapter1", cells, [hero])
    session.enemies = [EnemyState("射手", 6, 6)]

    view = session.snapshot()["enemies"][0]

    assert view["pos"] is None
    assert view["range"] == 3
    assert view["move_points"] == 0


def test_game_session_binds_cells_and_rejects_attack_outside_weapon_range():
    cells = grid(5, 1)
    hero = player(seat=1, x=0, y=0, weapon="长剑")
    rng = ScriptedRng()
    resolver = CombatResolver(rng)
    session, opening = start_encounter(
        cells, [hero], [{"name": "Boss", "position": [3, 0]}], resolver=resolver
    )

    assert opening["phase"] == PHASE_COMBAT
    assert resolver.cells is session.cells
    boss = session.enemies[0]
    assert (boss.x, boss.y) == (3, 0)
    before = session.snapshot()
    with pytest.raises(SessionError, match="不在射程内"):
        session.step({"type": "action", "action": "attack", "target": 0})

    # 射程拒绝是回合级非法操作：不泄漏 CombatError，不掷骰/结算/换人/写日志。
    assert session.snapshot() == before
    assert boss.hp == 40 and rng.calls == []
    assert session.phase == PHASE_COMBAT and session.current_seat == hero.seat


def test_game_session_rejects_attack_with_blocked_line_of_sight_as_session_error():
    cells = grid(5, 2)
    block(cells, (1, 0))
    ranger = player(seat=1, x=0, y=0, role="游侠", weapon="长弓")
    target = enemy("射手", 2, 0)
    rng = ScriptedRng()
    session = combat_session(cells, [ranger], [target], CombatResolver(rng))
    before = session.snapshot()

    with pytest.raises(SessionError, match="视线被阻挡"):
        session.step({"type": "action", "action": "attack", "target": 0})

    assert session.snapshot() == before
    assert target.hp == 6 and rng.calls == []

# ---- 探索占格与非对称越过 ----


def test_explore_crossing_an_enemy_cell_costs_two_move_points():
    """中间格跨过敌人花 2 点（固定），不叠加其下的困难地形。"""
    cells = grid(4, 1)
    hero = player(seat=1, x=0, y=0, weapon="长剑")
    blocker = enemy("杂兵", 1, 0)
    session = GameSession("chapter1", cells, [hero])
    session.enemies = [blocker]
    session.move_points[hero.seat] = 4  # 4 - 敌人 2 - 普通终点 1 = 1

    result = session.step({"type": "move", "path": [[1, 0], [2, 0]]})

    assert (hero.x, hero.y) == (2, 0)
    assert session.move_points[hero.seat] == 1  # 4 - 敌人 2 - 普通 1 = 1
    assert (blocker.x, blocker.y) == (1, 0)
    assert result["players"][0]["pos"] == [2, 0]
    assert session.phase == PHASE_EXPLORE


def test_enemy_cell_costs_two_even_when_its_terrain_is_difficult():
    """敌人格成本固定 2，不叠加其下的困难地形。"""
    cells = grid(4, 1)
    cells[(1, 0)] = Cell(terrain=DIFFICULT)
    hero = player(seat=1, x=0, y=0, weapon="长剑")
    blocker = enemy("杂兵", 1, 0)
    session = GameSession("chapter1", cells, [hero])
    session.enemies = [blocker]
    session.move_points[hero.seat] = 5  # 5 - 敌人 2 - 普通 1 = 2

    session.step({"type": "move", "path": [[1, 0], [2, 0]]})

    assert (hero.x, hero.y) == (2, 0)
    assert session.move_points[hero.seat] == 2  # 敌人格固定 2，不叠加困难地形


@pytest.mark.parametrize(
    "teammate_terrain",
    [config.TERRAIN_PASSABLE, DIFFICULT],
)
def test_explore_crossing_a_teammate_cell_costs_one_fixed(teammate_terrain):
    """中间格跨过队友按原地形耗力（PR #62 spec）：空地 1，困难地形 2。"""
    cells = grid(4, 1)
    cells[(1, 0)] = Cell(terrain=teammate_terrain)
    hero = player(seat=1, x=0, y=0, weapon="长剑")
    ally = player(seat=2, x=1, y=0, weapon="长剑")
    session = GameSession("chapter1", cells, [hero, ally])
    session.move_points[hero.seat] = 3

    session.step({"type": "move", "path": [[1, 0], [2, 0]]})

    assert (hero.x, hero.y) == (2, 0)
    assert (ally.x, ally.y) == (1, 0)
    # 队友中间格耗力 = 按原地形（PR #62 spec）；终点普通格 1
    expected = 3 - (2 if teammate_terrain == DIFFICULT else 1) - 1
    assert session.move_points[hero.seat] == expected


@pytest.mark.parametrize("occupant", ["enemy", "ally"])
def test_explore_cannot_end_a_move_on_an_occupied_cell(occupant):
    cells = grid(3, 1)
    hero = player(seat=1, x=0, y=0, weapon="长剑")
    if occupant == "enemy":
        # 敌人不在路径中间，而在整段路径的终点；验证先验后动、不会先走到 (1,0)。
        session = GameSession("chapter1", cells, [hero])
        session.enemies = [enemy("杂兵", 2, 0)]
        path = [[1, 0], [2, 0]]
    else:
        ally = player(seat=2, x=1, y=0, weapon="长剑")
        session = GameSession("chapter1", cells, [hero, ally])
        path = [[1, 0]]
    before = session.snapshot()

    with pytest.raises(SessionError, match="目标格已被占据"):
        session.step({"type": "move", "path": path})

    assert (hero.x, hero.y) == (0, 0)
    assert session.move_points[hero.seat] == hero.move
    assert session.snapshot() == before


# ---- 敌人回合：绕过占格与射程/视线正例 ----


def test_enemy_turn_detours_around_a_downed_player_to_approach_another():
    cells = grid(4, 2)
    downed = player(seat=1, x=1, y=0, hp=1)
    downed.take_damage(1)
    alive = player(seat=2, x=2, y=1, weapon="长剑")
    goblin = enemy("杂兵", 0, 0, move_points=99)
    resolver = RecordingResolver()
    session = combat_session(cells, [downed, alive], [goblin], resolver)

    result = session.step({"type": "end_turn"})

    # 直线上的倒地玩家仍占格；BFS 绕行 (0,1)→(1,1)，停在另一名玩家旁边。
    assert (goblin.x, goblin.y) == (1, 1)
    assert goblin.move_points == 1
    assert (downed.x, downed.y) == (1, 0) and (alive.x, alive.y) == (2, 1)
    assert [action for action, _, _ in resolver.calls] == ["enemy_turn"]
    assert any("移动到 (1, 1)" in line for line in result["log"])
    assert result["current_seat"] == alive.seat


def test_archer_in_range_with_clear_line_of_sight_attacks_in_enemy_round():
    cells = grid(4, 1)
    hero = player(seat=1, x=3, y=0)
    archer = enemy("射手", 0, 0, move_points=99)
    rng = ScriptedRng([15, 4])
    session = combat_session(cells, [hero], [archer], CombatResolver(rng))

    result = session.step({"type": "end_turn"})

    # 距离 3 在射手射程内且视线通畅：原地攻击，15+2≥11 命中，d6=4 扣血。
    assert (archer.x, archer.y) == (0, 0)
    assert archer.move_points == 3
    assert hero.hp == hero.max_hp - 4 == 24
    assert rng.calls == [(1, 20), (1, 6)]
    assert any("命中" in line for line in result["log"])
    assert not any("移动到" in line for line in result["log"])
    assert result["current_seat"] == hero.seat
