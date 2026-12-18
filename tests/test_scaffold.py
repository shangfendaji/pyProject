"""脚手架冒烟测试：确认 game 包可正常导入、config 数值已载入。"""

from game import config


def test_roles_loaded():
    assert set(config.ROLES) == {"战士", "游侠", "法师", "医师"}


def test_weapons_loaded():
    assert set(config.WEAPONS) == {"长剑", "长弓", "法杖", "权杖"}


def test_enemies_loaded():
    assert set(config.ENEMIES) == {"杂兵", "射手", "Boss"}
