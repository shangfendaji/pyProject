"""enemy 模块：模板读取和选目标 AI。"""

import pytest

from game import config
from game.character import PlayerCharacter
from game.enemy import choose_target, get_enemy_template
from game.session import EnemyState


@pytest.mark.parametrize("name", list(config.ENEMIES))
def test_get_enemy_template_returns_config_data(name):
    assert get_enemy_template(name) == config.ENEMIES[name]


def test_get_enemy_template_rejects_unknown_name():
    with pytest.raises(ValueError, match="未知敌人"):
        get_enemy_template("不存在的敌人")


def make_player(seat=1, role="战士", hp=None):
    return PlayerCharacter(f"玩家{seat}", role, seat, hp=hp)


def test_choose_target_picks_the_lowest_hp_alive_player():
    healthy = make_player(1, hp=20)
    wounded = make_player(2, hp=4)

    target = choose_target(EnemyState("杂兵", 8, 8), [healthy, wounded])

    assert target is wounded


def test_choose_target_breaks_hp_ties_by_smallest_seat():
    seat_two = make_player(2, hp=5)
    seat_one = make_player(1, hp=5)

    target = choose_target(EnemyState("Boss", 40, 40), [seat_two, seat_one])

    assert target is seat_one


def test_choose_target_skips_down_players():
    downed = make_player(1, hp=0)
    alive = make_player(2, hp=10)

    assert downed.down is True
    assert choose_target(EnemyState("杂兵", 8, 8), [downed, alive]) is alive


def test_choose_target_returns_none_when_everyone_is_down_or_empty():
    downed = make_player(1)
    downed.take_damage(999)
    enemy = EnemyState("杂兵", 8, 8)

    assert choose_target(enemy, [downed]) is None
    assert choose_target(enemy, []) is None


def test_choose_target_returns_none_for_a_down_enemy():
    alive = make_player(1)

    assert choose_target(EnemyState("杂兵", 0, 8), [alive]) is None


def test_choose_target_does_not_mutate_players_or_enemy():
    players = [make_player(1, hp=11), make_player(2, hp=4)]
    enemy = EnemyState("Boss", 40, 40, boss=True)
    before_players = [player.to_dict() for player in players]
    before_enemy = (enemy.name, enemy.hp, enemy.max_hp, enemy.boss)

    chosen = choose_target(enemy, players)

    assert chosen is players[1]
    assert [player.to_dict() for player in players] == before_players
    assert before_players[0] != before_players[1]
    assert (enemy.name, enemy.hp, enemy.max_hp, enemy.boss) == before_enemy
