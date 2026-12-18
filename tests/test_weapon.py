"""weapon 模块：从 config 读取武器，并提供射程计算。"""

from dataclasses import FrozenInstanceError

import pytest

from game import config
from game.dice import parse_dice
from game.weapon import (
    Weapon,
    all_weapons,
    get_weapon,
    in_attack_range,
    manhattan_distance,
)


@pytest.mark.parametrize("name", list(config.WEAPONS))
def test_weapon_fields_match_config(name):
    expected = config.WEAPONS[name]
    weapon = get_weapon(name)

    assert weapon.name == name
    assert weapon.kind == expected["kind"]
    assert weapon.hit_bonus == expected["hit_bonus"]
    assert weapon.damage_dice == expected["damage_dice"]
    assert weapon.range == expected["range"]


def test_all_weapons_returns_every_config_entry_in_order():
    weapons = all_weapons()

    assert isinstance(weapons, tuple)
    assert [weapon.name for weapon in weapons] == list(config.WEAPONS)
    assert all(isinstance(weapon, Weapon) for weapon in weapons)


def test_weapon_names_are_unknown_errors():
    with pytest.raises(ValueError, match="未知武器"):
        get_weapon("不存在的武器")


@pytest.mark.parametrize(
    ("name", "ranged"),
    [("长剑", False), ("长弓", True), ("法杖", True), ("权杖", False)],
)
def test_is_ranged_follows_config_kind(name, ranged):
    assert get_weapon(name).is_ranged is ranged


def test_can_reach_includes_zero_and_range_but_not_past_it():
    bow = get_weapon("长弓")  # range 4

    assert bow.can_reach(0) is True
    assert bow.can_reach(1) is True
    assert bow.can_reach(4) is True
    assert bow.can_reach(5) is False
    assert bow.can_reach(-1) is False


def test_weapon_is_frozen():
    sword = get_weapon("长剑")

    with pytest.raises(FrozenInstanceError):
        sword.hit_bonus = 99


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [((0, 0), (0, 0), 0), ((0, 0), (2, 3), 5), ((3, 5), (3, 5), 0), ((-1, 2), (2, -2), 7)],
)
def test_manhattan_distance(a, b, expected):
    assert manhattan_distance(a, b) == expected


def test_in_attack_range_uses_manhattan_distance_and_inclusive_edge():
    bow = get_weapon("长弓")

    assert in_attack_range((0, 0), (2, 2), bow.range) is True   # 距离 4，正好到边界
    assert in_attack_range((0, 0), (2, 3), bow.range) is False  # 距离 5，超出
    assert in_attack_range((0, 0), (0, 0), bow.range) is True
    assert in_attack_range((0, 0), (1, 0), 0) is False
    assert in_attack_range((0, 0), (1, 0), -1) is False


def test_melee_range_is_adjacent_only():
    sword = get_weapon("长剑")

    assert in_attack_range((1, 1), (1, 2), sword.range) is True
    assert in_attack_range((1, 1), (1, 3), sword.range) is False


@pytest.mark.parametrize("name", list(config.WEAPONS))
def test_every_configured_damage_dice_is_parsable(name):
    count, sides = parse_dice(get_weapon(name).damage_dice)
    assert count >= 1 and sides >= 2
