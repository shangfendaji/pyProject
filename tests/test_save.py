"""SaveManager 与技能/法术数据表测试（v1.4）。

覆盖 spec 验收标准 4：find_by_name 按名检索；
以及 data/skills.json / data/spells.json 的加载与字段完整性。
"""

import pytest

from game import config
from game.character import PlayerCharacter
from game.save import SaveManager, SaveForbiddenError


@pytest.fixture
def save_dir(tmp_path):
    return tmp_path / "saves"


@pytest.fixture
def manager(save_dir):
    return SaveManager(save_dir=save_dir)


def _save_two_players(manager, slot=1):
    chars = [
        PlayerCharacter("丁铭", "战士", 1, weapon="长剑"),
        PlayerCharacter("刘雨杰", "游侠", 2),
    ]
    manager.save(
        slot=slot,
        chapter="chapter1",
        characters=chars,
        consumed_events=["E_001"],
        defeated_enemies=[],
    )
    return chars


class TestSaveLoadRoundtrip:
    def test_save_and_load_characters(self, manager):
        _save_two_players(manager)
        chapter, chars, consumed, defeated = manager.load_characters(1)
        assert chapter == "chapter1"
        assert len(chars) == 2
        assert chars[0].name == "丁铭"
        assert chars[0].max_hp == 28
        assert chars[0].attributes["力量"] == 16
        assert consumed == ["E_001"]

    def test_save_forbidden_in_combat(self, manager):
        with pytest.raises(SaveForbiddenError):
            manager.save(
                slot=1, chapter="chapter1", characters=[],
                consumed_events=[], defeated_enemies=[], in_combat=True,
            )


class TestFindByName:
    def test_hit_returns_character(self, manager):
        _save_two_players(manager)
        found = manager.find_by_name("丁铭")
        assert found is not None
        assert found.role == "战士"
        assert found.max_hp == 28
        assert found.weapon_name == "长剑"

    def test_miss_returns_none(self, manager):
        _save_two_players(manager)
        assert manager.find_by_name("不存在的玩家") is None

    def test_empty_save_dir_returns_none(self, manager):
        assert manager.find_by_name("任何人") is None

    def test_search_across_slots(self, manager):
        _save_two_players(manager, slot=1)
        manager.save(
            slot=2, chapter="chapter1",
            characters=[PlayerCharacter("谢诗祺", "法师", 3)],
            consumed_events=[], defeated_enemies=[],
        )
        found = manager.find_by_name("谢诗祺")
        assert found is not None
        assert found.role == "法师"
        assert found.max_mana == 34


class TestSkillSpellData:
    """数据表覆盖 4 职业的伤害类与治疗类；字段满足结算需要。"""

    REQUIRED = {"id", "name", "roles", "kind", "cost", "attribute", "range"}

    @pytest.mark.parametrize("loader", [config.load_skills, config.load_spells])
    def test_entries_have_required_fields(self, loader):
        entries = loader()
        assert entries, "数据表不能为空"
        for entry in entries:
            assert self.REQUIRED <= set(entry), f"缺字段：{entry.get('id')}"
            assert entry["kind"] in ("damage", "heal")
            assert entry["attribute"] in config.ATTRIBUTES
            assert entry["cost"] >= 0
            assert isinstance(entry["roles"], list) and entry["roles"]
            if entry["kind"] == "damage":
                assert "damage_dice" in entry
            else:
                assert "heal_dice" in entry

    def test_all_four_roles_covered(self):
        covered = set()
        for entry in config.load_skills() + config.load_spells():
            covered.update(entry["roles"])
        assert {"战士", "游侠", "法师", "医师"} <= covered

    def test_fire_bolt_matches_spec_example(self):
        """spec 验收 3 例：火焰箭伤害类法术，1d6 + 智力调整。"""
        fire = next(e for e in config.load_spells() if e["name"] == "火焰箭")
        assert fire["kind"] == "damage"
        assert fire["damage_dice"] == "1d6"
        assert fire["attribute"] == "智力"

    def test_role_slots_reference_existing_entries(self):
        """ROLES 的技能/法术槽位 id 必须存在于数据表，且数据表 roles 覆盖该职业。"""
        skills = {e["id"]: e for e in config.load_skills()}
        spells = {e["id"]: e for e in config.load_spells()}
        for role, tmpl in config.ROLES.items():
            for sid in tmpl["skills"]:
                assert sid in skills, f"{role} 槽位引用不存在的技能 {sid}"
                assert role in skills[sid]["roles"]
            for sid in tmpl["spells"]:
                assert sid in spells, f"{role} 槽位引用不存在的法术 {sid}"
                assert role in spells[sid]["roles"]

    def test_each_role_has_damage_and_heal_options(self):
        """每职业的技能+法术合集中兼有伤害类与治疗类（通用条目计入）。"""
        for role, tmpl in config.ROLES.items():
            entries = [
                e for e in config.load_skills() + config.load_spells()
                if e["id"] in tmpl["skills"] + tmpl["spells"]
            ]
            kinds = {e["kind"] for e in entries}
            assert kinds == {"damage", "heal"}, f"{role} 缺少伤害或治疗类"
