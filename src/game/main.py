"""入口：本地单机对局（联机入口见 issue #10）。

单机模式用状态机直驱：输入把玩家操作翻译成意图，渲染把状态机广播的快照
画出来，跑的是与 `net/server.py` 完全相同的 `game.session.GameSession`，
没有第二份对局逻辑。

刘雨杰的 ui 模块（pygame 渲染 / 键鼠输入）与 board / combat 尚未接入时，
`run_single` 的 `read` / `write` 是可注入的 IO 端口，默认用控制台文本适配器；
地图用事件数据里的 `position` 生成临时全通行地图，战斗结算用占位适配器。
#11 集成真实模块时只替换这些适配器，状态机与主循环不动。
"""

from __future__ import annotations

import argparse
import random
import sys

from game import config
from game.character import PlayerCharacter
from game.event import EventEngine
from game.session import (
    PHASE_COMBAT,
    PHASE_OVER,
    Cell,
    GameSession,
    SessionError,
)

DEFAULT_CHAPTER = "chapter1"

# seat 序 → 职业：1 战士、2 游侠、3 法师、4 医师（同 config.ROLES 定义顺序）。
ROLE_ORDER = tuple(config.ROLES)

QUIT = "quit"

HELP_TEXT = (
    "指令：move <x> <y>（走到相邻格）、investigate（调查当前格）、"
    "attack <敌人序号>、end（结束回合）、quit（退出）"
)


class PlaceholderResolver:
    """战斗结算占位适配器。

    ⚠ 仅为在 combat / enemy（谢诗祺）接入前跑通单机主循环，内含的命中判定与
    固定伤害不是正式战斗规则：#11 集成真实模块时必须整体删除本类，不要复用为
    正式结算逻辑。状态机只照常读结算后的 HP。
    """

    PLAYER_DAMAGE = 2
    ENEMY_DAMAGE = 1

    def __init__(self, rng=None):
        self.rng = rng or random.Random()

    def resolve(self, action, actor, target):
        if action == "attack":
            return {"log": [self._player_attack(actor, target)]}
        if action == "enemy_turn":
            return {"log": self._enemy_attack(actor, target)}
        return {"log": []}

    def _player_attack(self, player, enemy):
        ac = config.ENEMIES[enemy.name]["ac"]
        if self.rng.randint(1, 20) + player.hit_bonus < ac:
            return f"{player.name} 未命中 {enemy.name}"
        enemy.hp = max(0, enemy.hp - self.PLAYER_DAMAGE)
        return f"{player.name} 命中 {enemy.name}，造成 {self.PLAYER_DAMAGE} 点伤害"

    def _enemy_attack(self, enemy, players):
        player = next((item for item in players if not item.down), None)
        if player is None:
            return []
        attack = config.ENEMIES[enemy.name]["attack"]
        if self.rng.randint(1, 20) + attack < player.ac:
            return [f"{enemy.name} 未命中 {player.name}"]
        player.take_damage(self.ENEMY_DAMAGE)
        return [f"{enemy.name} 命中 {player.name}，造成 {self.ENEMY_DAMAGE} 点伤害"]


def build_players(count=2):
    """按 seat 序生成 count 名角色（默认 2 人，最多 4 人）。"""
    if not 1 <= count <= len(ROLE_ORDER):
        raise ValueError(f"玩家人数需在 1–{len(ROLE_ORDER)} 之间：{count}")
    return [
        PlayerCharacter(f"玩家{seat}", ROLE_ORDER[seat - 1], seat)
        for seat in range(1, count + 1)
    ]


def build_placeholder_cells(events):
    """board 接入前的临时地图：全图可通行，调查点按事件数据里的 position 摆放。"""
    positions = [
        (int(definition["position"][0]), int(definition["position"][1]))
        for definition in events.values()
        if "position" in definition
    ]
    if not positions:
        return {}
    width = max(x for x, _ in positions) + 1
    height = max(y for _, y in positions) + 1
    cells = {(x, y): Cell() for x in range(width) for y in range(height)}
    for event_id, definition in events.items():
        if "position" not in definition:
            continue
        position = (int(definition["position"][0]), int(definition["position"][1]))
        cells[position] = Cell(event_id=event_id)
    return cells


def build_local_session(
    chapter=DEFAULT_CHAPTER, player_count=2, *, rng=None, cells=None
):
    """装配一局本地对局：事件引擎读 data/events，地图与战斗结算用占位适配器。"""
    rng = rng or random.Random()
    engine = EventEngine(chapter, rng=rng)
    return GameSession(
        chapter_id=chapter,
        cells=build_placeholder_cells(engine.events) if cells is None else cells,
        players=build_players(player_count),
        event_engine=engine,
        resolver=PlaceholderResolver(rng),
        rng=rng,
    )


def parse_intent(command):
    """一行控制台输入 → 状态机意图；无法识别返回 None，quit 返回 QUIT。"""
    parts = command.split()
    if not parts:
        return None
    head, *args = parts
    if head in ("quit", "exit", "q"):
        return QUIT
    if head == "move" and len(args) == 2:
        try:
            x, y = (int(arg) for arg in args)
        except ValueError:
            return None
        return {"type": "move", "path": [[x, y]]}
    if head == "investigate":
        return {"type": "action", "action": "investigate"}
    if head == "attack" and len(args) == 1:
        try:
            target = int(args[0])
        except ValueError:
            return None
        return {"type": "action", "action": "attack", "target": target}
    if head == "end":
        return {"type": "end_turn"}
    return None


def render_view(view, write):
    """把状态机广播快照渲染成文本（ui 模块接入前的默认渲染器）。"""
    write(f"—— {view['phase']} ——")
    if view["phase"] == PHASE_COMBAT:
        for enemy in view["enemies"]:
            state = "倒地" if enemy["down"] else f"HP {enemy['hp']}/{enemy['max_hp']}"
            boss = "（Boss）" if enemy["boss"] else ""
            write(f"  [{enemy['index']}] {enemy['name']}{boss} {state}")
    for player in view["players"]:
        state = "倒地" if player["downed"] else f"HP {player['hp']}/{player['max_hp']}"
        write(
            f"  seat {player['seat']} {player['name']} 位置 {tuple(player['pos'])}"
            f" 移动力 {player['move_points']} {state}"
        )
    for entry in view.get("log", []):
        write(f"  · {entry}")
    if view["phase"] == PHASE_OVER:
        write(f"对局结束：{view['outcome']}")


def run_single(session, *, read, write):
    """单机主循环：渲染快照 → 读取意图 → 驱动状态机，直到对局结束或输入结束。"""
    write(f"{config.GAME_NAME} v{config.VERSION} 单机模式")
    write(HELP_TEXT)
    render_view(session.snapshot(), write)

    while session.phase != PHASE_OVER:
        line = read()
        if line is None:
            return
        command = line.strip()
        if not command:
            continue
        if command == "help":
            write(HELP_TEXT)
            continue
        intent = parse_intent(command)
        if intent == QUIT:
            return
        if intent is None:
            write(f"无法识别：{command}；{HELP_TEXT}")
            continue
        if intent.get("action") == "attack" and session.phase != PHASE_COMBAT:
            write("非法操作：攻击只在战斗阶段可用")
            continue
        try:
            view = session.step(intent)
        except SessionError as exc:
            write(f"非法操作：{exc}")
            continue
        render_view(view, write)


def _console_read():
    """读一行控制台输入；输入流结束（EOF）返回 None 表示退出。"""
    try:
        return input("> ")
    except EOFError:
        return None


def main(argv=None) -> int:
    """游戏入口：`--single` 启动本地对局。"""
    parser = argparse.ArgumentParser(
        prog="game.main", description=f"{config.GAME_NAME} 本地单机对局"
    )
    parser.add_argument(
        "--single", action="store_true", help="本地单机对局（无需网络）"
    )
    parser.add_argument(
        "--chapter", default=DEFAULT_CHAPTER, help="章节 ID（默认 chapter1）"
    )
    parser.add_argument(
        "--players",
        type=int,
        default=2,
        choices=range(1, len(ROLE_ORDER) + 1),
        help="本地角色数量（1–4，默认 2）",
    )
    args = parser.parse_args(argv)

    if not args.single:
        parser.print_help()
        return 1

    session = build_local_session(args.chapter, args.players)
    run_single(session, read=_console_read, write=print)
    return 0


if __name__ == "__main__":
    sys.exit(main())
