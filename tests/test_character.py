"""PlayerCharacter 单元测试。

覆盖 spec 验收标准 1-4 + 边界行为（倒地 / 徒手 / 异常）。
"""

import pytest

from game.character import PlayerCharacter
from game import config


# ---------------------------------------------------------------------------
# 验收标准 1：职业模板加载
# ---------------------------------------------------------------------------


class TestCreationFromRoleTemplate:
    """按职业名创建，自动套用 config.ROLES 模板数值。"""

    def test_warrior_defaults(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        assert p.hp == 24
        assert p.max_hp == 24
        assert p.attack == 2
        assert p.strength == 3
        assert p.ac == 16
        assert p.move == 3
        assert p.name == "丁铭"
        assert p.role == "战士"
        assert p.seat == 1
        assert p.weapon is None
        assert p.weapon_name is None
        assert p.hp == p.max_hp  # 默认满血
        assert p.down is False

    def test_ranger_defaults(self):
        p = PlayerCharacter("刘雨杰", "游侠", 2)
        assert p.hp == 16
        assert p.max_hp == 16
        assert p.attack == 4
        assert p.strength == 1
        assert p.ac == 14
        assert p.move == 4

    def test_mage_defaults(self):
        p = PlayerCharacter("谢诗祺", "法师", 3)
        assert p.hp == 14
        assert p.max_hp == 14
        assert p.attack == 3
        assert p.strength == 0
        assert p.ac == 12

    def test_healer_defaults(self):
        p = PlayerCharacter("罗铭熙", "医师", 4)
        assert p.hp == 16
        assert p.max_hp == 16
        assert p.attack == 2
        assert p.strength == 1
        assert p.ac == 13

    def test_unknown_role_raises(self):
        with pytest.raises(ValueError, match="未知职业"):
            PlayerCharacter("X", "不存在的职业", 1)

    def test_custom_hp_overrides_template(self):
        p = PlayerCharacter("丁铭", "战士", 1, hp=10)
        assert p.hp == 10
        assert p.max_hp == 24  # max_hp 仍来自模板

    def test_x_y_defaults(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        assert p.x == 0
        assert p.y == 0
        p2 = PlayerCharacter("丁铭", "战士", 1, x=3, y=5)
        assert p2.x == 3
        assert p2.y == 5


# ---------------------------------------------------------------------------
# 验收标准 2：武器接口（hit_bonus / damage_dice / weapon_range）
# ---------------------------------------------------------------------------


class TestWeaponInterface:
    """装备武器后返回命中修正、伤害骰、射程。"""

    def test_sword_hit_bonus(self):
        p = PlayerCharacter("丁铭", "战士", 1, weapon="长剑")
        assert p.hit_bonus == 2 + 1  # attack(2) + sword hit_bonus(1)

    def test_sword_damage_dice(self):
        p = PlayerCharacter("丁铭", "战士", 1, weapon="长剑")
        assert p.damage_dice == "1d6"

    def test_sword_range(self):
        p = PlayerCharacter("丁铭", "战士", 1, weapon="长剑")
        assert p.weapon_range == 1

    def test_longbow_ranger(self):
        p = PlayerCharacter("刘雨杰", "游侠", 2, weapon="长弓")
        assert p.hit_bonus == 4 + 2
        assert p.damage_dice == "1d6"
        assert p.weapon_range == 4

    def test_staff_mage(self):
        p = PlayerCharacter("谢诗祺", "法师", 3, weapon="法杖")
        assert p.hit_bonus == 3 + 1
        assert p.damage_dice == "2d6"
        assert p.weapon_range == 3

    def test_unarmed_defaults(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        assert p.hit_bonus == 2         # 只有职业 attack
        assert p.damage_dice == "1d4"   # 徒手默认
        assert p.weapon_range == 1      # 徒手默认
        assert p.weapon is None

    def test_equip_changes_stats(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        assert p.hit_bonus == 2
        p.equip("长剑")
        assert p.hit_bonus == 3
        assert p.weapon_name == "长剑"
        assert p.weapon is not None

    def test_unequip_restores_unarmed(self):
        p = PlayerCharacter("丁铭", "战士", 1, weapon="长剑")
        p.unequip()
        assert p.weapon is None
        assert p.weapon_name is None
        assert p.hit_bonus == 2
        assert p.damage_dice == "1d4"
        assert p.weapon_range == 1

    def test_unknown_weapon_raises(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        with pytest.raises(ValueError, match="未知武器"):
            p.equip("魔法剑")


# ---------------------------------------------------------------------------
# 验收标准 3：伤害 · 治疗 · 倒地 · 复活
# ---------------------------------------------------------------------------


class TestDamageHealDownRevive:
    """受伤扣血、治疗、倒地判定（HP ≤ 0）、复活。"""

    def test_take_damage_reduces_hp(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        actual = p.take_damage(3)
        assert actual == 3
        assert p.hp == 21
        assert p.down is False

    def test_take_damage_kills(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        p.take_damage(24)
        assert p.hp == 0
        assert p.is_down() is True
        assert p.down is True

    def test_take_damage_overkill_capped(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        actual = p.take_damage(100)
        assert actual == 24   # 实际只扣了 24
        assert p.hp == 0
        assert p.is_down() is True

    def test_take_damage_negative_ignored(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        actual = p.take_damage(-5)
        assert actual == 0
        assert p.hp == 24

    def test_take_damage_when_down_noop(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        p.take_damage(24)  # 倒地
        hp_before = p.hp
        actual = p.take_damage(10)
        assert actual == 0
        assert p.hp == hp_before  # 仍为 0

    def test_heal_restores(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        p.take_damage(5)
        actual = p.heal(3)
        assert actual == 3
        assert p.hp == 22

    def test_heal_capped_by_max_hp(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        p.take_damage(2)
        actual = p.heal(100)
        assert actual == 2    # 最多恢复 2
        assert p.hp == 24

    def test_heal_when_down_noop(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        p.take_damage(24)
        actual = p.heal(10)
        assert actual == 0
        assert p.hp == 0
        assert p.is_down() is True

    def test_heal_negative_ignored(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        actual = p.heal(-3)
        assert actual == 0
        assert p.hp == 24

    def test_revive_restores_half_max_hp(self):
        """复活恢复 50% 最大 HP（向上取整），覆盖偶数 / 奇数 max_hp。"""
        # 偶数 max_hp=14，整除
        p = PlayerCharacter("谢诗祺", "法师", 3)
        p.take_damage(14)
        assert p.is_down() is True
        assert p.revive() == 7
        assert p.hp == 7
        assert p.is_down() is False

        # 真实构造奇数 max_hp=23，向上取整 (23+1)//2 = 12
        p2 = PlayerCharacter.from_dict({
            "name": "测试", "role": "战士", "seat": 1,
            "hp": 0, "max_hp": 23, "move": 3, "attack": 2,
            "strength": 3, "ac": 16, "weapon_name": None,
            "x": 0, "y": 0, "down": True,
        })
        assert p2.revive() == 12
        assert p2.hp == 12
        assert p2.is_down() is False

    def test_revive_when_alive_noop(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        actual = p.revive()
        assert actual == 0
        assert p.hp == 24
        assert p.is_down() is False

    def test_is_down_alias(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        assert p.is_down() is False
        p.take_damage(24)
        assert p.is_down() is True


# ---------------------------------------------------------------------------
# 验收标准 4：序列化往返
# ---------------------------------------------------------------------------


class TestSerializationRoundtrip:
    """to_dict / from_dict 完整往返还原。"""

    def test_full_roundtrip(self):
        p = PlayerCharacter("丁铭", "战士", 1, weapon="长剑", x=2, y=4)
        p.take_damage(5)
        data = p.to_dict()
        p2 = PlayerCharacter.from_dict(data)
        assert p2.name == "丁铭"
        assert p2.role == "战士"
        assert p2.seat == 1
        assert p2.hp == 19
        assert p2.max_hp == 24
        assert p2.weapon_name == "长剑"
        assert p2.weapon is not None
        assert p2.weapon["hit_bonus"] == 1
        assert p2.hit_bonus == p.hit_bonus
        assert p2.damage_dice == p.damage_dice
        assert p2.weapon_range == p.weapon_range
        assert p2.x == 2
        assert p2.y == 4
        assert p2.is_down() == p.is_down()
        assert p2.move == p.move
        assert p2.strength == p.strength
        assert p2.ac == p.ac
        assert p2.attack == p.attack

    def test_roundtrip_down_character(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        p.take_damage(24)
        data = p.to_dict()
        p2 = PlayerCharacter.from_dict(data)
        assert p2.hp == 0
        assert p2.is_down() is True
        assert p2.down is True

    def test_roundtrip_no_weapon(self):
        p = PlayerCharacter("刘雨杰", "游侠", 2)
        data = p.to_dict()
        p2 = PlayerCharacter.from_dict(data)
        assert p2.weapon is None
        assert p2.weapon_name is None
        assert p2.hit_bonus == 4  # 只有 attack，无武器加成

    def test_from_dict_backward_compat_missing_x_y(self):
        old = {
            "name": "丁铭",
            "role": "战士",
            "seat": 1,
            "hp": 20,
            "max_hp": 24,
            "move": 3,
            "attack": 2,
            "strength": 3,
            "ac": 16,
            "weapon_name": None,
            "down": False,
            # 故意没有 x / y 字段
        }
        p = PlayerCharacter.from_dict(old)
        assert p.x == 0
        assert p.y == 0
        assert p.hp == 20

    def test_from_dict_backward_compat_missing_down(self):
        old = {
            "name": "丁铭",
            "role": "战士",
            "seat": 1,
            "hp": 0,
            "max_hp": 24,
            "move": 3,
            "attack": 2,
            "strength": 3,
            "ac": 16,
            "weapon_name": "长剑",
            "x": 0,
            "y": 0,
            # 故意没有 down 字段
        }
        p = PlayerCharacter.from_dict(old)
        assert p.is_down() is True  # hp=0 推断 down=True
        assert p.down is True

    def test_from_dict_with_weapon_restores_weapon_dict(self):
        data = {
            "name": "丁铭", "role": "战士", "seat": 1,
            "hp": 24, "max_hp": 24, "move": 3, "attack": 2,
            "strength": 3, "ac": 16, "weapon_name": "长弓",
            "x": 0, "y": 0, "down": False,
        }
        p = PlayerCharacter.from_dict(data)
        assert p.weapon is config.WEAPONS["长弓"]
        assert p.weapon_name == "长弓"
        assert p.hit_bonus == 2 + 2  # attack + longbow hit_bonus
        assert p.weapon_range == 4


# ---------------------------------------------------------------------------
# repr 辅助
# ---------------------------------------------------------------------------


class TestRepr:
    def test_alive_repr(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        assert "丁铭" in repr(p)
        assert "战士" in repr(p)
        assert "seat=1" in repr(p)
        assert "HP 24/24" in repr(p)

    def test_down_repr(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        p.take_damage(24)
        assert "倒地" in repr(p)
