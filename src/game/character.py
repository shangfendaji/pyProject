"""玩家角色与职业。

角色属性：HP、移动力、攻击、力量、闪避 AC；职业模板见 config.ROLES。
武器装备后影响命中修正、伤害骰与射程。倒地时跳过行动且不可选作目标。

模块职责（丁铭）：
- PlayerCharacter 纯数据 + 行为接口
- to_dict / from_dict 序列化（供存档与网络）
"""

from __future__ import annotations

from typing import Any

from game import config


class PlayerCharacter:
    """玩家角色。职业模板从 config.ROLES 读取。

    Attributes:
        name: 玩家在游戏里的名字（丁铭 / shangfendaji 等，用于 UI 标识）。
        role: 职业名，必须是 config.ROLES 的 key。
        seat: 座位序号 1–4，影响回合顺序。
        hp: 当前 HP。
        max_hp: 最大 HP（初始化自职业模板）。
        move: 每回合移动力。
        attack: 命中修正基础值（d20 加攻击属性）。
        strength: 伤害修正基础值（伤害骰加力量属性）。
        ac: 闪避值；攻击结果需 >= ac 才命中。
        weapon: 武器字典，来自 config.WEAPONS 的值；None 表示徒手。
        x, y: 地图坐标（占位，board.py 定稿后由外部写入）。
        down: 是否倒地（HP <= 0）。
    """

    def __init__(
        self,
        name: str,
        role: str,
        seat: int,
        *,
        weapon: str | None = None,
        hp: int | None = None,
        x: int = 0,
        y: int = 0,
    ) -> None:
        if role not in config.ROLES:
            raise ValueError(f"未知职业：{role}，可选：{list(config.ROLES)}")
        tmpl = config.ROLES[role]
        self.name = name
        self.role = role
        self.seat = seat
        self.max_hp: int = tmpl["hp"]
        self.hp: int = hp if hp is not None else self.max_hp
        self.move: int = tmpl["move"]
        self.attack: int = tmpl["attack"]
        self.strength: int = tmpl["strength"]
        self.ac: int = tmpl["ac"]
        self.weapon_name: str | None = weapon
        self.weapon: dict | None = (
            config.WEAPONS[weapon] if weapon is not None else None
        )
        self.x = x
        self.y = y
        self.down: bool = self.hp <= 0
        self.evacuated: bool = False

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
        """总命中修正：职业攻击属性 + 武器命中加成。"""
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
            "hp": self.hp,
            "max_hp": self.max_hp,
            "move": self.move,
            "attack": self.attack,
            "strength": self.strength,
            "ac": self.ac,
            "weapon_name": self.weapon_name,
            "x": self.x,
            "y": self.y,
            "down": self.down,
            "evacuated": self.evacuated,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PlayerCharacter":
        """从 to_dict 输出还原。缺失 weapon_name 时按 None 处理；
        缺失 evacuated 时默认 False（兼容旧存档）。
        """
        role = data["role"]
        seat = data["seat"]
        name = data["name"]
        obj = cls.__new__(cls)
        obj.name = name
        obj.role = role
        obj.seat = seat
        obj.max_hp = data["max_hp"]
        obj.hp = data["hp"]
        obj.move = data["move"]
        obj.attack = data["attack"]
        obj.strength = data["strength"]
        obj.ac = data["ac"]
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
