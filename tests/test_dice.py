"""dice 模块：NdX 解析、掷骰与满值。"""

import random

import pytest

from game.dice import DiceError, RollResult, max_roll, parse_dice, roll


class ScriptedRng:
    """按给定序列返回 randint，并记录每次请求的范围。"""

    def __init__(self, values):
        self.values = list(values)
        self.calls = []

    def randint(self, a, b):
        self.calls.append((a, b))
        if not self.values:
            raise AssertionError(f"随机序列已耗尽，仍然请求 randint({a}, {b})")
        value = self.values.pop(0)
        assert a <= value <= b
        return value


@pytest.mark.parametrize(
    ("notation", "expected"),
    [
        ("2d6", (2, 6)),
        ("d20", (1, 20)),
        ("D20", (1, 20)),
        ("2D6", (2, 6)),
        (" d20 ", (1, 20)),
        ("3d8", (3, 8)),
    ],
)
def test_parse_dice_accepts_valid_notation(notation, expected):
    assert parse_dice(notation) == expected


@pytest.mark.parametrize(
    "notation",
    ["", "   ", "d", "6", "2d", "0d6", "-1d6", "1d1", "1d0", "1d6x", "1d6+2", "1.5d6"],
)
def test_parse_dice_rejects_invalid_notation(notation):
    with pytest.raises(DiceError):
        parse_dice(notation)


def test_dice_error_is_a_value_error():
    assert issubclass(DiceError, ValueError)


def test_parse_dice_rejects_non_string():
    with pytest.raises(DiceError):
        parse_dice(None)


def test_roll_uses_one_random_draw_per_die():
    rng = ScriptedRng([3, 6])

    result = roll("2d6", rng)

    assert result == RollResult(count=2, sides=6, values=(3, 6))
    assert result.total == 9
    assert result.maximum == 12
    assert rng.calls == [(1, 6), (1, 6)]
    assert rng.values == []


def test_roll_implicit_single_die_uses_d20_bounds():
    rng = ScriptedRng([17])

    result = roll("D20", rng)

    assert result == RollResult(count=1, sides=20, values=(17,))
    assert rng.calls == [(1, 20)]


def test_roll_with_seeded_random_is_deterministic():
    first = roll("3d6", random.Random(42))
    second = roll("3d6", random.Random(42))

    assert first == second


def test_roll_values_are_in_range_for_default_random_source():
    rng = random.Random(2026)
    for _ in range(30):
        result = roll("3d8", rng)
        assert len(result.values) == result.count == 3
        assert all(1 <= value <= 8 for value in result.values)
        assert result.total == sum(result.values)
        assert result.maximum == 24


def test_max_roll_returns_all_max_and_never_uses_rng():
    result = max_roll("3d8")

    assert result == RollResult(count=3, sides=8, values=(8, 8, 8))
    assert result.total == 24
    assert result.maximum == 24


def test_max_roll_still_validates_notation():
    with pytest.raises(DiceError):
        max_roll("0d6")


def test_roll_result_total_follows_supplied_values():
    result = RollResult(count=2, sides=6, values=(1, 2))

    assert result.total == 3
    assert result.maximum == 12
