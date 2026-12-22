"""常量与 v1 数值配置。

集中存放角色、武器、敌人等已定案的数值，供 combat / character / enemy 等模块引用。
数值初稿见设计访谈，平衡性调整在此统一修改。
"""

from __future__ import annotations

import json
from pathlib import Path

# ---- 通用 ----
GAME_NAME = "新闻4要素"
VERSION = "0.1.0"

# ---- 骰子 ----
DIE_D20 = 20
DIE_D6 = 6

# ---- 距离 ----
# 射程与攻击范围统一用曼哈顿距离（棋盘横竖行走步数）。
DISTANCE_MANHATTAN = "manhattan"

# ---- 角色（职业） ----
# v1.4：职业不再写死 HP/移动力/命中/伤害/AC 定值，全部改由六大属性派生。
# 字段：hp_bonus(HP加值), stamina_bonus(体力加值), mana_bonus(魔力加值),
#       default_attributes(快速开局默认属性，角色创建界面走完整 33 点分配)
# 职业可用技能/法术不在此重复维护——data/skills.json / spells.json 的
# roles 数组是唯一事实源，用 skills_for_role / spells_for_role 反查。
ROLES = {
    "战士": {
        "hp_bonus": 6, "stamina_bonus": 3, "mana_bonus": 0,
        "default_attributes": {
            "力量": 16, "敏捷": 12, "体质": 12,
            "智力": 5, "感知": 8, "魅力": 10,
        },
    },
    "游侠": {
        "hp_bonus": 4, "stamina_bonus": 2, "mana_bonus": 0,
        "default_attributes": {
            "力量": 10, "敏捷": 16, "体质": 10,
            "智力": 8, "感知": 12, "魅力": 7,
        },
    },
    "法师": {
        "hp_bonus": -4, "stamina_bonus": -2, "mana_bonus": 6,
        "default_attributes": {
            "力量": 10, "敏捷": 12, "体质": 8,
            "智力": 16, "感知": 12, "魅力": 5,
        },
    },
    "医师": {
        "hp_bonus": 0, "stamina_bonus": 0, "mana_bonus": 3,
        "default_attributes": {
            "力量": 8, "敏捷": 12, "体质": 12,
            "智力": 10, "感知": 16, "魅力": 5,
        },
    },
}

# 六大属性名（与 GLOSSARY 一致）；分配规则：每属性基础 5 + 33 点自由分配，单属性 ≤16。
ATTRIBUTES = ("力量", "敏捷", "体质", "智力", "感知", "魅力")
ATTRIBUTE_BASE = 5
ATTRIBUTE_POOL = 33
ATTRIBUTE_MAX = 16

# ---- 武器 ----
# 字段：kind(近战/远程), hit_bonus(命中加成), damage_dice(伤害骰 NdX), range(射程)
WEAPONS = {
    "长剑": {"kind": "近战", "hit_bonus": 1, "damage_dice": "1d6", "range": 1},
    "长弓": {"kind": "远程", "hit_bonus": 2, "damage_dice": "1d6", "range": 4},
    "法杖": {"kind": "远程", "hit_bonus": 1, "damage_dice": "2d6", "range": 3},
    "权杖": {"kind": "近战", "hit_bonus": 0, "damage_dice": "1d6", "range": 1},
}

# ---- 敌人 ----
# 字段：hp, move, attack, damage_dice, ac, range, boss(击败即判胜)
ENEMIES = {
    "杂兵": {"hp": 8, "move": 3, "attack": 1, "damage_dice": "1d6", "ac": 10, "range": 1},
    "射手": {"hp": 6, "move": 3, "attack": 2, "damage_dice": "1d6", "ac": 11, "range": 3},
    "Boss": {"hp": 40, "move": 3, "attack": 4, "damage_dice": "2d6", "ac": 15, "range": 2, "boss": True},
}

# ---- 地形 ----
TERRAIN_PASSABLE = "可通行"
TERRAIN_BLOCKED = "阻挡"
TERRAIN_DIFFICULT = "困难地形"

# ---- 技能 / 法术数据（v1.4） ----
# 技能消耗体力、法术消耗魔力；只做伤害类（damage）与治疗类（heal）。
_DATA_DIR = Path(__file__).resolve().parents[2] / "data"


def load_skills() -> list[dict]:
    """加载技能数据表（data/skills.json）。"""
    with (_DATA_DIR / "skills.json").open("r", encoding="utf-8") as f:
        return json.load(f)


def load_spells() -> list[dict]:
    """加载法术数据表（data/spells.json）。"""
    with (_DATA_DIR / "spells.json").open("r", encoding="utf-8") as f:
        return json.load(f)


def skills_for_role(role: str) -> list[dict]:
    """该职业可用的技能列表（数据表 roles 数组为唯一事实源）。"""
    return [e for e in load_skills() if role in e["roles"]]


def spells_for_role(role: str) -> list[dict]:
    """该职业可用的法术列表（数据表 roles 数组为唯一事实源）。"""
    return [e for e in load_spells() if role in e["roles"]]


# ---- 技能 / 法术动作元信息（单一事实源，避免 session / combat 各处重复分支） ----
# label：日志用的中文名；id_key：意图里的 id 字段名；
# spend：消耗的资源扣减方法名；load：数据表加载器。
ABILITY_ACTIONS = {
    "skill": {
        "label": "技能",
        "id_key": "skill_id",
        "spend": "spend_stamina",
        "load": load_skills,
    },
    "spell": {
        "label": "法术",
        "id_key": "spell_id",
        "spend": "spend_mana",
        "load": load_spells,
    },
}


def ability_entry(action: str, ability_id: str) -> dict | None:
    """按 id 查技能/法术条目（action 取 'skill' / 'spell'）；未知返回 None。

    combat 与 session 共用这一入口，避免两处各写一份查表逻辑。
    """
    meta = ABILITY_ACTIONS.get(action)
    if meta is None:
        return None
    for entry in meta["load"]():
        if entry["id"] == ability_id:
            return entry
    return None
