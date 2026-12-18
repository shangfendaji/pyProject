"""对局状态机：初始化与探索阶段（纯模型，不依赖 pygame / socket）。

编排一局游戏的回合轮转：按 seat 序轮流行动，当前玩家每回合「移动 + 1 行动」；
移动遵守地形（阻挡不可入、困难地形多耗 1 移动力），调查调查点触发事件。
战斗结算、角色与事件引擎由适配器注入（见 docs/specs/shangfendaji/网络与主循环.md）。
"""

from dataclasses import dataclass

from game import config

PHASE_EXPLORE = "探索阶段"
PHASE_COMBAT = "战斗阶段"


@dataclass(frozen=True)
class Cell:
    """地图格子：地形 + 绑定的调查点事件 ID。"""

    terrain: str = config.TERRAIN_PASSABLE
    event_id: str | None = None


class SessionError(RuntimeError):
    """非法指令：违反回合、地形或阶段约束。"""


class GameSession:
    """一局游戏的状态机。"""

    def __init__(self, chapter_id, cells, players, event_engine=None, resolver=None, rng=None):
        self.chapter_id = chapter_id
        self.cells = dict(cells)
        self.players = list(players)
        self.event_engine = event_engine
        self.resolver = resolver
        self.rng = rng
        self.phase = PHASE_EXPLORE
        self.log = []
        self.consumed_points = set()
        self.pending_spawn = None

        self.current_seat = min(
            (player.seat for player in self.players if not player.downed),
            default=None,
        )
        self._start_turn()

    def _current_player(self):
        for player in self.players:
            if player.seat == self.current_seat:
                return player
        return None

    def _require_current_player(self):
        player = self._current_player()
        if player is None:
            raise SessionError("当前没有可行动的玩家")
        return player

    def _start_turn(self):
        """回合开始：重置当前玩家的移动力。"""
        player = self._current_player()
        if player is not None:
            player.move_points = player.move

    def step(self, intent):
        """处理一条玩家意图，返回广播给所有客户端的结果。"""
        if self.phase != PHASE_EXPLORE:
            raise SessionError(f"当前处于{self.phase}，不能执行探索指令")
        kind = intent.get("type")
        if kind == "move":
            return self._handle_move(intent)
        if kind == "action":
            return self._handle_action(intent)
        if kind == "end_turn":
            return self._end_turn()
        raise SessionError(f"未知指令类型：{kind}")

    def _handle_action(self, intent):
        player = self._require_current_player()
        action = intent.get("action")
        if action == "investigate":
            return self._handle_investigate(player)
        if action in ("attack", "heal", "revive"):
            return self._handle_resolve(player, action, intent.get("target"))
        raise SessionError(f"未知行动：{action}")

    def _handle_investigate(self, player):
        cell = self.cells.get(player.pos)
        if cell is None or not cell.event_id:
            raise SessionError(f"此处没有可调查的调查点：{player.pos}")
        point = (player.pos, cell.event_id)
        if point in self.consumed_points:
            raise SessionError(f"调查点已调查过：{player.pos}")
        if self.event_engine is None:
            raise SessionError("事件引擎未接入")

        result = self.event_engine.run(
            cell.event_id,
            {
                "chapter": self.chapter_id,
                "actor": player,
                "position": player.pos,
                "rng": self.rng,
            },
        )
        self.consumed_points.add(point)
        log = [f"{player.name} 调查了 {player.pos}"]
        log.extend(getattr(result, "log", None) or [])

        spawn_request = getattr(result, "spawn_request", None)
        if spawn_request:
            self.phase = PHASE_COMBAT
            self.pending_spawn = spawn_request
            log.append("进入战斗阶段")
            return self._broadcast(log)
        return self._finish_turn(log)

    def _handle_resolve(self, player, action, target_seat):
        if self.resolver is None:
            raise SessionError("战斗结算未接入")
        target = self._player_by_seat(target_seat)
        if target is None:
            raise SessionError(f"{action} 需要指定目标：{target_seat}")
        if action == "revive" and not target.downed:
            raise SessionError(f"复活目标未倒地：{target_seat}")

        detail = self.resolver.resolve(action, player, target)
        log = [f"{player.name} 执行了 {action}"]
        if isinstance(detail, dict) and detail.get("log"):
            log.extend(detail["log"])
        return self._finish_turn(log)

    def _end_turn(self):
        player = self._require_current_player()
        self._advance_turn()
        return self._broadcast([f"{player.name} 结束回合"])

    def _finish_turn(self, log):
        """行动用完即换人（战斗阶段由 #6 接管，不在此推进）。"""
        self._advance_turn()
        return self._broadcast(log)

    def _advance_turn(self):
        seats = sorted(player.seat for player in self.players if not player.downed)
        if not seats:
            return
        if self.current_seat in seats:
            index = seats.index(self.current_seat)
            self.current_seat = seats[(index + 1) % len(seats)]
        else:
            self.current_seat = seats[0]
        self._start_turn()

    def _player_by_seat(self, seat):
        for player in self.players:
            if player.seat == seat:
                return player
        return None

    def _handle_move(self, intent):
        player = self._require_current_player()
        path = intent.get("path") or []
        if not path:
            raise SessionError("移动路径为空")

        cost = 0
        position = player.pos
        for step in path:
            target = (step[0], step[1])
            if abs(target[0] - position[0]) + abs(target[1] - position[1]) != 1:
                raise SessionError(f"只能走到相邻格：{position} -> {target}")
            cell = self.cells.get(target)
            if cell is None:
                raise SessionError(f"目标格在地图外：{target}")
            if cell.terrain == config.TERRAIN_BLOCKED:
                raise SessionError(f"阻挡地形不可进入：{target}")
            cost += 2 if cell.terrain == config.TERRAIN_DIFFICULT else 1
            if cost > player.move_points:
                raise SessionError(f"移动力不足：需要 {cost}，剩余 {player.move_points}")
            position = target

        player.pos = position
        player.move_points -= cost
        return self._broadcast([f"{player.name} 移动到 {position}"])

    def _broadcast(self, log):
        self.log.extend(log)
        return {
            "type": "broadcast",
            "chapter": self.chapter_id,
            "phase": self.phase,
            "current_seat": self.current_seat,
            "players": [self._player_view(player) for player in self.players],
            "log": list(log),
        }

    @staticmethod
    def _player_view(player):
        return {
            "seat": player.seat,
            "name": player.name,
            "pos": list(player.pos),
            "hp": player.hp,
            "max_hp": player.max_hp,
            "move_points": player.move_points,
            "downed": player.downed,
        }
