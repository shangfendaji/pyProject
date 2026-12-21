"""PlayerCharacter 单元测试（v1.4 六大属性派生模型）。

覆盖 spec 验收标准：
1. 六大属性派生 HP/移动/命中/伤害/AC 与公式一致
2. 属性点校验（33 点合法；34 点或单属性 17 抛异常）
3. to_dict/from_dict 往返保留六大属性与体力/魔力；旧存档兼容
4. 武器接口、伤害/治疗/倒地/复活、体力/魔力消耗恢复
"""

import pytest

from game.character import PlayerCharacter
from game import config


# ---------------------------------------------------------------------------
# 验收标准 1：六大属性派生
# ---------------------------------------------------------------------------


class TestDerivedStats:
    """默认属性派生值与 DnD 公式一致（HP=10+体质+加值，命中=力量调整值等）。"""

    def test_warrior_defaults(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        # 默认属性：力量16 敏捷12 体质12 智力5 感知8 魅力10
        assert p.attributes == {
            "力量": 16, "敏捷": 12, "体质": 12,
            "智力": 5, "感知": 8, "魅力": 10,
        }
        assert p.max_hp == 10 + 12 + 6 == 28
        assert p.hp == 28
        assert p.move == 3            # 敏捷 12 → 3 格
        assert p.attack == 3          # 力量调整值 (16-10)//2
        assert p.strength == 3
        assert p.ac == 10 + 1 == 11   # 敏捷调整值 (12-10)//2
        assert p.max_stamina == 5 + (16 + 12) // 2 + 3 == 22
        assert p.stamina == 22
        assert p.max_mana == 5 + 8 + 0 == 13
        assert p.mana == 13
        assert p.name == "丁铭"
        assert p.role == "战士"
        assert p.seat == 1
        assert p.weapon is None
        assert p.down is False

    def test_ranger_defaults(self):
        p = PlayerCharacter("刘雨杰", "游侠", 2)
        # 力量10 敏捷16 体质10 智力8 感知12 魅力7
        assert p.max_hp == 10 + 10 + 4 == 24
        assert p.move == 4            # 敏捷 16 → 4 格
        assert p.attack == 0
        assert p.strength == 0
        assert p.ac == 10 + 3 == 13
        assert p.max_stamina == 5 + 10 + 2 == 17
        assert p.max_mana == 8 + 12 + 0 == 20

    def test_mage_defaults(self):
        p = PlayerCharacter("谢诗祺", "法师", 3)
        # 力量10 敏捷12 体质8 智力16 感知12 魅力5
        assert p.max_hp == 10 + 8 - 4 == 14
        assert p.move == 3
        assert p.attack == 0
        assert p.strength == 0
        assert p.ac == 11
        assert p.max_stamina == 5 + 9 - 2 == 12
        assert p.max_mana == 16 + 12 + 6 == 34

    def test_healer_defaults(self):
        p = PlayerCharacter("罗铭熙", "医师", 4)
        # 力量8 敏捷12 体质12 智力10 感知16 魅力5
        assert p.max_hp == 10 + 12 + 0 == 22
        assert p.move == 3
        assert p.attack == -1         # 力量调整值 (8-10)//2 = -1
        assert p.strength == -1
        assert p.ac == 11
        assert p.max_stamina == 5 + 10 + 0 == 15
        assert p.max_mana == 10 + 16 + 3 == 29

    def test_custom_attributes_derivation(self):
        """spec 验收 1 风格：显式属性创建，派生值与公式一致。"""
        attrs = {
            "力量": 16, "敏捷": 12, "体质": 12,
            "智力": 5, "感知": 8, "魅力": 10,
        }
        p = PlayerCharacter("自定义", "战士", 1, attributes=attrs)
        assert p.max_hp == 28
        assert p.move == 3
        assert p.ac == 11
        assert p.attack == p.strength == 3

    def test_move_thresholds(self):
        """移动档位：敏捷 ≤10→2，11–13→3，14–16→4。"""
        base = {"力量": 10, "敏捷": 10, "体质": 10,
                "智力": 10, "感知": 10, "魅力": 10}
        # 总额外 33 点：用敏捷调档，其余属性平衡
        cases = [(10, 2), (11, 3), (13, 3), (14, 4), (16, 4)]
        for dex, expected in cases:
            attrs = dict(base, 敏捷=dex)
            # 剩余点数堆到力量（不超 16 即可）
            remaining = 33 - sum(v - 5 for v in attrs.values())
            attrs["力量"] += remaining
            p = PlayerCharacter("测", "战士", 1, attributes=attrs)
            assert p.move == expected, f"敏捷 {dex} 应得 {expected} 格"

    def test_ability_mod(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        assert p.ability_mod("力量") == 3    # (16-10)//2
        assert p.ability_mod("敏捷") == 1    # (12-10)//2
        assert p.ability_mod("体质") == 1
        assert p.ability_mod("智力") == -3   # (5-10)//2 = -3（向下取整）
        assert p.ability_mod("感知") == -1   # (8-10)//2 = -1
        with pytest.raises(ValueError, match="未知属性"):
            p.ability_mod("幸运")

    def test_unknown_role_raises(self):
        with pytest.raises(ValueError, match="未知职业"):
            PlayerCharacter("X", "不存在的职业", 1)

    def test_custom_hp_overrides_template(self):
        p = PlayerCharacter("丁铭", "战士", 1, hp=10)
        assert p.hp == 10
        assert p.max_hp == 28

    def test_x_y_defaults(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        assert p.x == 0 and p.y == 0
        p2 = PlayerCharacter("丁铭", "战士", 1, x=3, y=5)
        assert p2.x == 3 and p2.y == 5


# ---------------------------------------------------------------------------
# 验收标准 2：属性点分配校验
# ---------------------------------------------------------------------------


class TestAttributeValidation:
    """每属性基础 5 + 33 点自由分配，单属性 ≤16。"""

    def _valid(self):
        return {"力量": 16, "敏捷": 12, "体质": 12,
                "智力": 5, "感知": 8, "魅力": 10}  # 恰 33 点

    def test_valid_33_points_accepted(self):
        PlayerCharacter.validate_attributes(self._valid())  # 不抛异常

    def test_34_points_rejected(self):
        attrs = self._valid()
        attrs["魅力"] += 1  # 34 点
        with pytest.raises(ValueError, match="33"):
            PlayerCharacter.validate_attributes(attrs)

    def test_32_points_rejected(self):
        attrs = self._valid()
        attrs["魅力"] -= 1  # 32 点
        with pytest.raises(ValueError, match="33"):
            PlayerCharacter.validate_attributes(attrs)

    def test_single_attribute_17_rejected(self):
        attrs = self._valid()
        attrs["力量"] = 17
        attrs["智力"] = 4  # 试图平衡点数，但低于基础 5 也会报错；先触发 17 上限
        with pytest.raises(ValueError):
            PlayerCharacter.validate_attributes(attrs)

    def test_attribute_below_base_rejected(self):
        attrs = self._valid()
        attrs["智力"] = 4
        attrs["魅力"] = 11  # 平衡总点数
        with pytest.raises(ValueError, match="基础值"):
            PlayerCharacter.validate_attributes(attrs)

    def test_missing_attribute_rejected(self):
        attrs = self._valid()
        del attrs["魅力"]
        with pytest.raises(ValueError, match="齐全"):
            PlayerCharacter.validate_attributes(attrs)

    def test_non_integer_rejected(self):
        attrs = self._valid()
        attrs["力量"] = 16.0
        with pytest.raises(ValueError, match="整数"):
            PlayerCharacter.validate_attributes(attrs)

    def test_constructor_enforces_validation(self):
        attrs = self._valid()
        attrs["魅力"] += 1
        with pytest.raises(ValueError):
            PlayerCharacter("X", "战士", 1, attributes=attrs)


# ---------------------------------------------------------------------------
# 武器接口
# ---------------------------------------------------------------------------


class TestWeaponInterface:
    """hit_bonus = 力量调整值 + 武器命中加成（v1.4 武器加成保留叠加）。"""

    def test_sword_hit_bonus(self):
        p = PlayerCharacter("丁铭", "战士", 1, weapon="长剑")
        assert p.hit_bonus == 3 + 1  # 力量调整值 3 + 长剑 1

    def test_sword_damage_dice_and_range(self):
        p = PlayerCharacter("丁铭", "战士", 1, weapon="长剑")
        assert p.damage_dice == "1d6"
        assert p.weapon_range == 1

    def test_longbow_ranger(self):
        p = PlayerCharacter("刘雨杰", "游侠", 2, weapon="长弓")
        assert p.hit_bonus == 0 + 2
        assert p.damage_dice == "1d6"
        assert p.weapon_range == 4

    def test_staff_mage(self):
        p = PlayerCharacter("谢诗祺", "法师", 3, weapon="法杖")
        assert p.hit_bonus == 0 + 1
        assert p.damage_dice == "2d6"
        assert p.weapon_range == 3

    def test_unarmed_defaults(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        assert p.hit_bonus == 3
        assert p.damage_dice == "1d4"
        assert p.weapon_range == 1
        assert p.weapon is None

    def test_equip_changes_stats(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        assert p.hit_bonus == 3
        p.equip("长剑")
        assert p.hit_bonus == 4
        assert p.weapon_name == "长剑"

    def test_unequip_restores_unarmed(self):
        p = PlayerCharacter("丁铭", "战士", 1, weapon="长剑")
        p.unequip()
        assert p.weapon is None
        assert p.hit_bonus == 3
        assert p.damage_dice == "1d4"
        assert p.weapon_range == 1

    def test_unknown_weapon_raises(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        with pytest.raises(ValueError, match="未知武器"):
            p.equip("魔法剑")


# ---------------------------------------------------------------------------
# 伤害 · 治疗 · 倒地 · 复活
# ---------------------------------------------------------------------------


class TestDamageHealDownRevive:
    def test_take_damage_reduces_hp(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        assert p.take_damage(3) == 3
        assert p.hp == 25
        assert p.down is False

    def test_take_damage_kills(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        p.take_damage(28)
        assert p.hp == 0
        assert p.is_down() is True

    def test_take_damage_overkill_capped(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        assert p.take_damage(100) == 28
        assert p.hp == 0

    def test_take_damage_negative_ignored(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        assert p.take_damage(-5) == 0
        assert p.hp == 28

    def test_take_damage_when_down_noop(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        p.take_damage(28)
        assert p.take_damage(10) == 0
        assert p.hp == 0

    def test_heal_restores(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        p.take_damage(5)
        assert p.heal(3) == 3
        assert p.hp == 26

    def test_heal_capped_by_max_hp(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        p.take_damage(2)
        assert p.heal(100) == 2
        assert p.hp == 28

    def test_heal_when_down_noop(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        p.take_damage(28)
        assert p.heal(10) == 0
        assert p.is_down() is True

    def test_heal_negative_ignored(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        assert p.heal(-3) == 0
        assert p.hp == 28

    def test_revive_restores_half_max_hp(self):
        # 偶数 max_hp=14 → 7
        p = PlayerCharacter("谢诗祺", "法师", 3)
        p.take_damage(14)
        assert p.revive() == 7
        assert p.hp == 7
        assert p.is_down() is False

        # 奇数 max_hp=23 → 12（旧存档字段沿用）
        p2 = PlayerCharacter.from_dict({
            "name": "测试", "role": "战士", "seat": 1,
            "hp": 0, "max_hp": 23, "move": 3, "attack": 2,
            "strength": 3, "ac": 16, "weapon_name": None,
            "x": 0, "y": 0, "down": True,
        })
        assert p2.revive() == 12
        assert p2.hp == 12

    def test_revive_when_alive_noop(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        assert p.revive() == 0
        assert p.hp == 28

    def test_is_down_alias(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        assert p.is_down() is False
        p.take_damage(28)
        assert p.is_down() is True


# ---------------------------------------------------------------------------
# 体力 / 魔力
# ---------------------------------------------------------------------------


class TestStaminaMana:
    def test_spend_stamina(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        p.spend_stamina(3)
        assert p.stamina == 19

    def test_spend_stamina_insufficient(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        with pytest.raises(ValueError, match="体力不足"):
            p.spend_stamina(23)
        assert p.stamina == 22  # 未扣减

    def test_restore_stamina_capped(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        p.spend_stamina(5)
        assert p.restore_stamina(100) == 5
        assert p.stamina == 22

    def test_spend_mana_insufficient(self):
        p = PlayerCharacter("谢诗祺", "法师", 3)
        with pytest.raises(ValueError, match="魔力不足"):
            p.spend_mana(35)
        assert p.mana == 34

    def test_restore_mana_capped(self):
        p = PlayerCharacter("谢诗祺", "法师", 3)
        p.spend_mana(4)
        assert p.restore_mana(1) == 1
        assert p.mana == 31


# ---------------------------------------------------------------------------
# 验收标准 3：序列化往返 + 旧存档兼容
# ---------------------------------------------------------------------------


class TestSerializationRoundtrip:
    def test_full_roundtrip(self):
        p = PlayerCharacter("丁铭", "战士", 1, weapon="长剑", x=2, y=4)
        p.take_damage(5)
        p.spend_stamina(3)
        p.spend_mana(2)
        data = p.to_dict()
        p2 = PlayerCharacter.from_dict(data)
        assert p2.name == "丁铭"
        assert p2.attributes == p.attributes  # 六大属性保留
        assert p2.hp == 23
        assert p2.max_hp == 28
        assert p2.stamina == 19
        assert p2.max_stamina == 22
        assert p2.mana == 11
        assert p2.max_mana == 13
        assert p2.weapon_name == "长剑"
        assert p2.hit_bonus == p.hit_bonus
        assert p2.x == 2 and p2.y == 4
        assert p2.move == p.move
        assert p2.strength == p.strength
        assert p2.ac == p.ac
        assert p2.attack == p.attack

    def test_roundtrip_down_character(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        p.take_damage(28)
        p2 = PlayerCharacter.from_dict(p.to_dict())
        assert p2.hp == 0
        assert p2.is_down() is True

    def test_roundtrip_no_weapon(self):
        p = PlayerCharacter("刘雨杰", "游侠", 2)
        p2 = PlayerCharacter.from_dict(p.to_dict())
        assert p2.weapon is None
        assert p2.hit_bonus == 0

    def test_from_dict_backward_compat_missing_x_y(self):
        old = {
            "name": "丁铭", "role": "战士", "seat": 1,
            "hp": 20, "max_hp": 24, "move": 3, "attack": 2,
            "strength": 3, "ac": 16, "weapon_name": None, "down": False,
        }
        p = PlayerCharacter.from_dict(old)
        assert p.x == 0 and p.y == 0
        assert p.hp == 20

    def test_from_dict_backward_compat_missing_down(self):
        old = {
            "name": "丁铭", "role": "战士", "seat": 1,
            "hp": 0, "max_hp": 24, "move": 3, "attack": 2,
            "strength": 3, "ac": 16, "weapon_name": "长剑",
            "x": 0, "y": 0,
        }
        p = PlayerCharacter.from_dict(old)
        assert p.is_down() is True

    def test_legacy_save_keeps_old_derived_values(self):
        """旧存档缺 attributes 时用默认属性，但派生字段沿用旧值。"""
        old = {
            "name": "丁铭", "role": "战士", "seat": 1,
            "hp": 20, "max_hp": 24, "move": 3, "attack": 2,
            "strength": 3, "ac": 16, "weapon_name": None, "down": False,
        }
        p = PlayerCharacter.from_dict(old)
        assert p.max_hp == 24      # 沿用旧存档值，不重算
        assert p.ac == 16
        assert p.attack == 2
        assert p.attributes["力量"] == 16  # 属性用职业默认

    def test_legacy_save_stamina_mana_default_to_max(self):
        """旧存档缺体力/魔力字段时默认为上限。"""
        old = {
            "name": "丁铭", "role": "战士", "seat": 1,
            "hp": 20, "max_hp": 24, "move": 3, "attack": 2,
            "strength": 3, "ac": 16, "weapon_name": None, "down": False,
        }
        p = PlayerCharacter.from_dict(old)
        assert p.stamina == p.max_stamina == 22
        assert p.mana == p.max_mana == 13

    def test_from_dict_with_weapon_restores_weapon_dict(self):
        data = {
            "name": "丁铭", "role": "战士", "seat": 1,
            "hp": 24, "max_hp": 24, "move": 3, "attack": 2,
            "strength": 3, "ac": 16, "weapon_name": "长弓",
            "x": 0, "y": 0, "down": False,
        }
        p = PlayerCharacter.from_dict(data)
        assert p.weapon is config.WEAPONS["长弓"]
        assert p.hit_bonus == 2 + 2  # 旧 attack=2 + 长弓 2
        assert p.weapon_range == 4


# ---------------------------------------------------------------------------
# repr
# ---------------------------------------------------------------------------


class TestRepr:
    def test_alive_repr(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        assert "丁铭" in repr(p)
        assert "seat=1" in repr(p)
        assert "HP 28/28" in repr(p)

    def test_down_repr(self):
        p = PlayerCharacter("丁铭", "战士", 1)
        p.take_damage(28)
        assert "倒地" in repr(p)
