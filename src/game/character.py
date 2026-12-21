"""玩家角色与职业。

v1.4：角色从「职业模板写死的 5 个数值」升级为「六大属性派生」。
创建时按 DnD 公式把力量/敏捷/体质/智力/感知/魅力一次性算成
HP / 移动 / 命中修正 / 伤害修正 / AC / 体力上限 / 魔力上限，
存进实例字段；战斗系统不感知属性、只读派生值。

模块职责（丁铭）：
- PlayerCharacter 纯数据 + 行为接口
- 六大属性校验（基础 5 + 33 点自由分配，单属性 ≤16）
- to_dict / from_dict 序列化（供存档与网络，旧存档缺字段时兼容）
"""

from __future__ import annotations

from typing import Any

from game import config


class PlayerCharacter:
    """玩家角色。六大属性派生派生值；职业只提供加值。

    Attributes:
        name: 玩家在游戏里的名字（存档检索键）。
        role: 职业名，必须是 config.ROLES 的 key。
        seat: 座位序号 1–4，影响回合顺序。
        attributes: 六大属性字典（力量/敏捷/体质/智力/感知/魅力）。
        hp: 当前 HP。
        max_hp: 最大 HP = 10 + 体质 + 职业HP加值。
        move: 每回合移动力（敏捷 ≤10→2，11–13→3，14–16→4）。
        attack: 命中修正 = 力量调整值。
        strength: 伤害修正 = 力量调整值。
        ac: 闪避值 = 10 + 敏捷调整值。
        stamina: 当前体力（技能消耗）。
        max_stamina: 体力上限 = 5 + (力量+体质)//2 + 职业体力加值。
        mana: 当前魔力（法术消耗）。
        max_mana: 魔力上限 = 智力 + 感知 + 职业魔力加值。
        weapon: 武器字典，来自 config.WEAPONS 的值；None 表示徒手。
        x, y: 地图坐标。
        down: 是否倒地（HP <= 0）。
        evacuated: 是否已撤离。
    """

    def __init__(
        self,
        name: str,
        role: str,
        seat: int,
        *,
        attributes: dict[str, int] | None = None,
        weapon: str | None = None,
        hp: int | None = None,
        x: int = 0,
        y: int = 0,
    ) -> None:
        if role not in config.ROLES:
            raise ValueError(f"未知职业：{role}，可选：{list(config.ROLES)}")
        tmpl = config.ROLES[role]
        if attributes is None:
            attributes = dict(tmpl["default_attributes"])
        self.validate_attributes(attributes)

        self.name = name
        self.role = role
        self.seat = seat
        self.attributes: dict[str, int] = dict(attributes)

        # 派生值（一次性算好，战斗系统只读这些字段）
        self.max_hp: int = 10 + self.attributes["体质"] + tmpl["hp_bonus"]
        self.hp: int = hp if hp is not None else self.max_hp
        self.move: int = self._derive_move(self.attributes["敏捷"])
        str_mod = self.ability_mod("力量")
        self.attack: int = str_mod
        self.strength: int = str_mod
        self.ac: int = 10 + self.ability_mod("敏捷")
        self.max_stamina: int = (
            5
            + (self.attributes["力量"] + self.attributes["体质"]) // 2
            + tmpl["stamina_bonus"]
        )
        self.stamina: int = self.max_stamina
        self.max_mana: int = (
            self.attributes["智力"] + self.attributes["感知"] + tmpl["mana_bonus"]
        )
        self.mana: int = self.max_mana

        self.weapon_name: str | None = weapon
        self.weapon: dict | None = (
            config.WEAPONS[weapon] if weapon is not None else None
        )
        self.x = x
        self.y = y
        self.down: bool = self.hp <= 0
        self.evacuated: bool = False

    # ---- 属性 ----

    @staticmethod
    def validate_attributes(attributes: dict[str, int]) -> None:
        """校验六大属性：六键齐全、每属性基础 5 + 33 点池、单属性 ≤16。

        总点数 = Σ(属性值 - 5)，必须恰为 33；单属性超过 16 或缺键抛 ValueError。
        """
        if set(attributes) != set(config.ATTRIBUTES):
            raise ValueError(
                f"六大属性必须齐全且仅含 {list(config.ATTRIBUTES)}，"
                f"收到：{sorted(attributes)}"
            )
        for attr, value in attributes.items():
            if not isinstance(value, int) or isinstance(value, bool):
                raise ValueError(f"{attr} 必须是整数：{value!r}")
            if value < config.ATTRIBUTE_BASE:
                raise ValueError(
                    f"{attr} 不能低于基础值 {config.ATTRIBUTE_BASE}：{value}"
                )
            if value > config.ATTRIBUTE_MAX:
                raise ValueError(
                    f"{attr} 超过单属性上限 {config.ATTRIBUTE_MAX}：{value}"
                )
        spent = sum(v - config.ATTRIBUTE_BASE for v in attributes.values())
        if spent != config.ATTRIBUTE_POOL:
            raise ValueError(
                f"属性点分配总额须为 {config.ATTRIBUTE_POOL}，"
                f"当前已分配 {spent}（Σ(属性-5)）"
            )

    def ability_mod(self, attr: str) -> int:
        """属性调整值 = (属性值 - 10) // 2（向下取整）。"""
        if attr not in config.ATTRIBUTES:
            raise ValueError(f"未知属性：{attr}，可选：{list(config.ATTRIBUTES)}")
        return (self.attributes[attr] - 10) // 2

    @staticmethod
    def _derive_move(dexterity: int) -> int:
        if dexterity <= 10:
            return 2
        if dexterity <= 13:
            return 3
        return 4

    # ---- 体力 / 魔力 ----

    def spend_stamina(self, amount: int) -> None:
        """消耗体力；不足抛 ValueError（由 combat 层包成 CombatError）。"""
        if amount < 0:
            raise ValueError("消耗量不能为负")
        if self.stamina < amount:
            raise ValueError(
                f"体力不足：需要 {amount}，当前 {self.stamina}"
            )
        self.stamina -= amount

    def spend_mana(self, amount: int) -> None:
        """消耗魔力；不足抛 ValueError。"""
        if amount < 0:
            raise ValueError("消耗量不能为负")
        if self.mana < amount:
            raise ValueError(f"魔力不足：需要 {amount}，当前 {self.mana}")
        self.mana -= amount

    def restore_stamina(self, amount: int) -> int:
        """恢复体力（不超上限），返回实际恢复量。"""
        amount = max(0, amount)
        actual = min(amount, self.max_stamina - self.stamina)
        self.stamina += actual
        return actual

    def restore_mana(self, amount: int) -> int:
        """恢复魔力（不超上限），返回实际恢复量。"""
        amount = max(0, amount)
        actual = min(amount, self.max_mana - self.mana)
        self.mana += actual
        return actual

    # ---- 武器接口 ----

    def equip(self, weapon_name: str) -> None:
        """装备武器（必须是 config.WEAPONS 的 key）。"""
        if weapon_name not in config.WEAPONS:
            raise ValueError(f"未知武器：{weapon_name}")
        self.weapon_name = weapon_name
        self.weapon = config.WEAPONS[weapon_name]

    def unequip(self) -> None:
        self.weapon_name = None
        self.weapon = None

    @property
    def hit_bonus(self) -> int:
        """总命中修正：力量调整值 + 武器命中加成。"""
        bonus = self.attack
        if self.weapon is not None:
            bonus += self.weapon["hit_bonus"]
        return bonus

    @property
    def damage_dice(self) -> str:
        """伤害骰记法（如 '1d6'）。徒手返回 '1d4'。"""
        if self.weapon is not None:
            return self.weapon["damage_dice"]
        return "1d4"

    @property
    def weapon_range(self) -> int:
        """射程（曼哈顿距离）。徒手返回 1。"""
        if self.weapon is not None:
            return self.weapon["range"]
        return 1

    # ---- 状态行为 ----

    def take_damage(self, amount: int) -> int:
        """扣 HP，返回实际扣减值。HP 不低于 0；HP ≤ 0 后标记 down=True。"""
        amount = max(0, amount)
        if self.down:
            return 0
        actual = min(amount, self.hp)
        self.hp -= actual
        if self.hp <= 0:
            self.hp = 0
            self.down = True
        return actual

    def heal(self, amount: int) -> int:
        """恢复 HP（不会超过 max_hp），返回实际恢复量。倒地角色不能治疗。"""
        amount = max(0, amount)
        if self.down:
            return 0
        actual = min(amount, self.max_hp - self.hp)
        self.hp += actual
        return actual

    def revive(self) -> int:
        """复活：恢复到 50% 最大 HP（向上取整），返回恢复量。仅 down=True 时生效。"""
        if not self.down:
            return 0
        target = (self.max_hp + 1) // 2
        self.hp = target
        self.down = False
        return target

    def is_down(self) -> bool:
        return self.down

    # ---- 序列化 ----

    def to_dict(self) -> dict[str, Any]:
        """完整状态快照，可直接 JSON 落盘。"""
        return {
            "name": self.name,
            "role": self.role,
            "seat": self.seat,
            "attributes": dict(self.attributes),
            "hp": self.hp,
            "max_hp": self.max_hp,
            "move": self.move,
            "attack": self.attack,
            "strength": self.strength,
            "ac": self.ac,
            "stamina": self.stamina,
            "max_stamina": self.max_stamina,
            "mana": self.mana,
            "max_mana": self.max_mana,
            "weapon_name": self.weapon_name,
            "x": self.x,
            "y": self.y,
            "down": self.down,
            "evacuated": self.evacuated,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PlayerCharacter":
        """从 to_dict 输出还原。

        旧存档兼容：
        - 缺 attributes 时用职业默认属性重新派生 max_hp/move/attack/strength/ac；
          若旧存档带这些派生字段则优先沿用旧值（保留当时的数值）。
        - 缺 stamina/mana 字段时默认为上限。
        - 缺 weapon_name / evacuated 按 None / False。
        """
        role = data["role"]
        seat = data["seat"]
        name = data["name"]
        tmpl = config.ROLES[role]
        attributes = data.get("attributes") or dict(tmpl["default_attributes"])

        obj = cls.__new__(cls)
        obj.name = name
        obj.role = role
        obj.seat = seat
        obj.attributes = dict(attributes)

        # 派生字段：旧存档带值沿用，否则按属性重算
        obj.max_hp = data.get(
            "max_hp", 10 + obj.attributes["体质"] + tmpl["hp_bonus"]
        )
        obj.hp = data["hp"]
        obj.move = data.get("move", cls._derive_move(obj.attributes["敏捷"]))
        default_str_mod = (obj.attributes["力量"] - 10) // 2
        obj.attack = data.get("attack", default_str_mod)
        obj.strength = data.get("strength", default_str_mod)
        obj.ac = data.get(
            "ac", 10 + (obj.attributes["敏捷"] - 10) // 2
        )
        default_max_stamina = (
            5
            + (obj.attributes["力量"] + obj.attributes["体质"]) // 2
            + tmpl["stamina_bonus"]
        )
        obj.max_stamina = data.get("max_stamina", default_max_stamina)
        obj.stamina = data.get("stamina", obj.max_stamina)
        default_max_mana = (
            obj.attributes["智力"] + obj.attributes["感知"] + tmpl["mana_bonus"]
        )
        obj.max_mana = data.get("max_mana", default_max_mana)
        obj.mana = data.get("mana", obj.max_mana)

        obj.weapon_name = data.get("weapon_name")
        obj.weapon = (
            config.WEAPONS[obj.weapon_name] if obj.weapon_name else None
        )
        obj.x = data.get("x", 0)
        obj.y = data.get("y", 0)
        obj.down = data.get("down", obj.hp <= 0)
        obj.evacuated = data.get("evacuated", False)
        return obj

    def __repr__(self) -> str:
        status = "倒地" if self.down else f"HP {self.hp}/{self.max_hp}"
        return f"<PlayerCharacter {self.name}({self.role}) seat={self.seat} {status}>"
