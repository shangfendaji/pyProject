"""常量与 v1 数值配置。

集中存放角色、武器、敌人等已定案的数值，供 combat / character / enemy 等模块引用。
数值初稿见设计访谈，平衡性调整在此统一修改。
"""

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
# 字段：hp, move, attack(命中), strength(伤害), ac(闪避值)
ROLES = {
    "战士": {"hp": 24, "move": 3, "attack": 2, "strength": 3, "ac": 16},
    "游侠": {"hp": 16, "move": 4, "attack": 4, "strength": 1, "ac": 14},
    "法师": {"hp": 14, "move": 3, "attack": 3, "strength": 0, "ac": 12},
    "医师": {"hp": 16, "move": 3, "attack": 2, "strength": 1, "ac": 13},
}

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
