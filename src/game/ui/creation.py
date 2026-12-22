"""角色创建界面的纯模型（v1.4，spec 3.2 / 3.6）。

准备阶段新玩家在本地拼一份角色构筑：六大属性分配（基础 5、± 步长 1、
下限 5、上限 16、共 33 点）、职业四选一（切换职业会清空技能/法术勾选）、
按 `config.skills_for_role` / `config.spells_for_role` 勾选可用项，并实时
算派生值预览。确认时由 `payload` 产出 `create_character` 的构筑字段——
座位与名称由服务器按连接推导，消息里不重复带 `seat` / `name`。

刻意不依赖 pygame / socket：绘制在 `game.ui.render`，点击翻译在
`game.ui.input`，页面切换与发送在 `game.main`。
"""

from __future__ import annotations

from game import config
from game.character import PlayerCharacter


class CharacterDraft:
    """一份尚未提交的角色构筑（纯数据 + 本地校验）。"""

    def __init__(self, name: str = "", role: str | None = None) -> None:
        if role is not None and role not in config.ROLES:
            raise ValueError(f"未知职业：{role}，可选：{list(config.ROLES)}")
        self.name = name
        # 默认选中第一个职业（config.ROLES 定义顺序：战士/游侠/法师/医师）。
        self.role = role or next(iter(config.ROLES))
        # 每项从基础值 5 起步，剩余点数一开始就是 33。
        self.attributes: dict[str, int] = {
            attribute: config.ATTRIBUTE_BASE for attribute in config.ATTRIBUTES
        }
        self.skills: set[str] = set()
        self.spells: set[str] = set()
        self.error = ""

    # ---- 属性 ----

    @property
    def spent(self) -> int:
        """已分配点数 = Σ(属性 - 基础值)。"""
        return sum(
            value - config.ATTRIBUTE_BASE for value in self.attributes.values()
        )

    @property
    def remaining(self) -> int:
        """剩余可分配点数（共 config.ATTRIBUTE_POOL 点）。"""
        return config.ATTRIBUTE_POOL - self.spent

    def adjust(self, attribute, delta) -> bool:
        """±1 调整一项属性；越界或点数不够时保持原值并返回 False。"""
        if attribute not in self.attributes:
            return False
        step = 1 if delta > 0 else -1 if delta < 0 else 0
        if step == 0:
            return False
        value = self.attributes[attribute] + step
        if value < config.ATTRIBUTE_BASE or value > config.ATTRIBUTE_MAX:
            return False
        if step > 0 and self.remaining < step:
            return False
        self.attributes[attribute] = value
        self.error = ""
        return True

    # ---- 职业 ----

    def select_role(self, role) -> bool:
        """切换职业；技能/法术可用列表随职业变化，勾选一并清空。"""
        if role not in config.ROLES:
            raise ValueError(f"未知职业：{role}，可选：{list(config.ROLES)}")
        if role == self.role:
            return False
        self.role = role
        self.skills.clear()
        self.spells.clear()
        self.error = ""
        return True

    # ---- 技能 / 法术 ----

    def available_skills(self) -> list[dict]:
        """本职业可勾选的技能（数据表 roles 数组是唯一事实源）。"""
        return config.skills_for_role(self.role)

    def available_spells(self) -> list[dict]:
        """本职业可勾选的法术。"""
        return config.spells_for_role(self.role)

    def toggle_skill(self, skill_id) -> bool:
        """勾选 / 取消一个技能；不在本职业可用列表时忽略并返回 False。"""
        return _toggle(self.skills, skill_id, self.available_skills())

    def toggle_spell(self, spell_id) -> bool:
        """勾选 / 取消一个法术；不在本职业可用列表时忽略并返回 False。"""
        return _toggle(self.spells, spell_id, self.available_spells())

    # ---- 预览与提交 ----

    def preview(self) -> dict:
        """派生值实时预览：HP / AC / 移动 / 命中 / 伤害 / 体力 / 魔力。

        本界面不选武器（3.2 未定义武器选择），命中与伤害按徒手算：
        命中 = 力量调整值，伤害 = 1d4 + 力量调整值。
        """
        stats = PlayerCharacter.preview_stats(self.role, self.attributes)
        strength = int(stats["strength"])
        return {
            "hp": stats["max_hp"],
            "ac": stats["ac"],
            "move": stats["move"],
            "hit": stats["attack"],
            "damage": f"1d4{strength:+d}" if strength else "1d4",
            "stamina": stats["max_stamina"],
            "mana": stats["max_mana"],
        }

    def payload(self) -> dict:
        """`create_character` 的构筑字段；还有点数没分配完时抛 ValueError。

        客户端先挡一道，避免把必然被服务器拒绝的消息发出去（服务器仍按 3.6
        逐条校验，客户端的判断不替代它）。
        """
        if self.remaining:
            raise ValueError(f"还有 {self.remaining} 点属性未分配")
        return {
            "role": self.role,
            "attributes": dict(self.attributes),
            "weapon": None,
            "skills": [
                entry["id"]
                for entry in self.available_skills()
                if entry["id"] in self.skills
            ],
            "spells": [
                entry["id"]
                for entry in self.available_spells()
                if entry["id"] in self.spells
            ],
        }


def _toggle(chosen: set[str], ability_id, entries) -> bool:
    """在 chosen 里切换一个技能/法术 id；不在可用列表时不动。"""
    if ability_id not in {entry["id"] for entry in entries}:
        return False
    if ability_id in chosen:
        chosen.discard(ability_id)
    else:
        chosen.add(ability_id)
    return True
