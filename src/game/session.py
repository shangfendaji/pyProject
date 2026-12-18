"""对局状态机：初始化、探索阶段与战斗阶段（纯模型，不依赖 pygame / socket）。

编排一局游戏的回合轮转：按 seat 序轮流行动，当前玩家每回合「移动 + 1 行动」；
移动遵守地形（阻挡不可入、困难地形多耗 1 移动力），调查调查点触发事件。
事件产生战斗时进入战斗阶段：玩家团队先手，全队行动完由敌人行动，双方交替直至
一方全灭——击败 Boss（或清空敌人）判胜，全体玩家倒地判负。
角色用 game.character.PlayerCharacter，事件结算由 EventEngine 完成，
命中/伤害/敌人 AI 等战斗结算通过 resolver 注入（见 docs/specs/shangfendaji/网络与主循环.md）。
"""

from dataclasses import dataclass

from game import config

PHASE_EXPLORE = "探索阶段"
PHASE_COMBAT = "战斗阶段"
PHASE_OVER = "结束阶段"

OUTCOME_WIN = "胜利"
OUTCOME_LOSE = "失败"

SIDE_PLAYERS = "玩家"
SIDE_ENEMIES = "敌人"


@dataclass(frozen=True)
class Cell:
    """地图格子：地形 + 绑定的调查点事件 ID。"""

    terrain: str = config.TERRAIN_PASSABLE
    event_id: str | None = None


@dataclass
class EnemyState:
    """战斗中的敌人槽位。

    状态机只持有身份与血量快照，命中/伤害由 resolver 落地（改 hp），
    这里只读 hp 判断是否倒下。
    """

    name: str
    hp: int
    max_hp: int
    boss: bool = False

    @property
    def down(self):
        return self.hp <= 0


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
        self.enemies = []
        self.active_side = SIDE_PLAYERS
        self.outcome = None

        # 移动力与事件消耗由状态机持有，不写进 PlayerCharacter 的持久字段。
        self.move_points = {}
        self.consumed_events = set()

        self.current_seat = min(
            (player.seat for player in self.players if not player.down),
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
            self.move_points[player.seat] = player.move

    def step(self, intent):
        """处理一条玩家意图，返回广播给所有客户端的结果。"""
        if self.phase == PHASE_OVER:
            raise SessionError("对局已结束")
        if self.phase == PHASE_COMBAT:
            return self._step_combat(intent)
        return self._step_explore(intent)

    def snapshot(self):
        """当前对局快照（不结算指令），形状与 step 返回的广播一致。"""
        return self._broadcast([])

    def _step_explore(self, intent):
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
        if action in ("heal", "revive"):
            return self._handle_resolve(
                player, action, intent.get("target"), self._finish_turn
            )
        if action == "attack":
            raise SessionError("探索阶段不能攻击")
        raise SessionError(f"未知行动：{action}")

    def _handle_investigate(self, player):
        position = self._position(player)
        cell = self.cells.get(position)
        if cell is None or not cell.event_id:
            raise SessionError(f"此处没有可调查的调查点：{position}")
        if cell.event_id in self.consumed_events:
            raise SessionError(f"调查点已调查过：{cell.event_id}")
        if self.event_engine is None:
            raise SessionError("事件引擎未接入")

        result = self.event_engine.run(
            cell.event_id,
            trigger=player,
            party=self.players,
            consumed=self.consumed_events,
        )
        if result is None:
            raise SessionError(f"事件已结算过：{cell.event_id}")

        log = [f"{player.name} 调查了 {position}"]
        if result.message:
            log.append(result.message)

        enemies = (result.spawn_request or {}).get("enemies") or []
        if enemies:
            self._enter_combat(enemies)
            log.append("进入战斗阶段")
            return self._broadcast(log)
        return self._finish_turn(log)

    def _enter_combat(self, enemy_names):
        """按 spawn_request 生成敌人槽位，玩家团队先手（当前玩家继续行动）。"""
        self.enemies = [self._make_enemy(name) for name in enemy_names]
        self.phase = PHASE_COMBAT
        self.active_side = SIDE_PLAYERS
        # 战斗阶段不移动，清掉探索阶段残留的移动力快照。
        self.move_points.clear()

    @staticmethod
    def _make_enemy(name):
        template = config.ENEMIES.get(name)
        if template is None:
            raise SessionError(f"未知敌人：{name}")
        hp = template["hp"]
        return EnemyState(
            name=name, hp=hp, max_hp=hp, boss=template.get("boss", False)
        )

    def _handle_resolve(self, player, action, target_seat, finish):
        if self.resolver is None:
            raise SessionError("战斗结算未接入")
        target = self._player_by_seat(target_seat)
        if target is None:
            raise SessionError(f"{action} 需要指定目标：{target_seat}")
        if action == "revive" and not target.down:
            raise SessionError(f"复活目标未倒地：{target_seat}")

        detail = self.resolver.resolve(action, player, target)
        log = [f"{player.name} 执行了 {action}"]
        if isinstance(detail, dict) and detail.get("log"):
            log.extend(detail["log"])
        return finish(log)

    def _end_turn(self):
        player = self._require_current_player()
        self._advance_turn()
        return self._broadcast([f"{player.name} 结束回合"])

    def _finish_turn(self, log):
        """行动用完即换人（探索阶段；战斗阶段走 _finish_combat_turn）。"""
        self._advance_turn()
        return self._broadcast(log)

    # ---- 战斗阶段 ----

    def _step_combat(self, intent):
        kind = intent.get("type")
        if kind == "action":
            player = self._require_current_player()
            action = intent.get("action")
            if action == "attack":
                return self._handle_attack(player, intent.get("target"))
            if action in ("heal", "revive"):
                return self._handle_resolve(
                    player, action, intent.get("target"), self._finish_combat_turn
                )
            raise SessionError(f"未知行动：{action}")
        if kind == "end_turn":
            player = self._require_current_player()
            return self._finish_combat_turn([f"{player.name} 结束回合"])
        raise SessionError(f"当前处于{self.phase}，不能执行{kind} 指令")

    def _handle_attack(self, player, target_index):
        """攻击敌人：目标为 self.enemies 的下标，命中/伤害由 resolver 落地。"""
        if self.resolver is None:
            raise SessionError("战斗结算未接入")
        enemy = self._enemy_by_index(target_index)
        detail = self.resolver.resolve("attack", player, enemy)
        log = [f"{player.name} 攻击了 {enemy.name}"]
        if isinstance(detail, dict) and detail.get("log"):
            log.extend(detail["log"])
        return self._finish_combat_turn(log)

    def _finish_combat_turn(self, log):
        """玩家行动完换下一名存活玩家；全队行动完由敌人行动，再回到玩家侧。"""
        if self._check_combat_outcome(log):
            return self._broadcast(log)
        if not self._advance_player_turn():
            self._run_enemy_round(log)
            if not self._check_combat_outcome(log):
                self._begin_player_round()
        return self._broadcast(log)

    def _advance_player_turn(self):
        """玩家侧换人；本回合已无人可行动时返回 False 并让出 current_seat。"""
        seats = sorted(player.seat for player in self.players if not player.down)
        if self.current_seat in seats:
            index = seats.index(self.current_seat)
            if index + 1 < len(seats):
                self.current_seat = seats[index + 1]
                return True
        self.current_seat = None
        return False

    def _begin_player_round(self):
        seats = sorted(player.seat for player in self.players if not player.down)
        self.current_seat = seats[0] if seats else None
        self.active_side = SIDE_PLAYERS

    def _run_enemy_round(self, log):
        """敌人侧行动：每个存活敌人调用一次 resolver，AI 与伤害由适配器落地。"""
        if self.resolver is None:
            raise SessionError("战斗结算未接入")
        self.active_side = SIDE_ENEMIES
        for enemy in self.enemies:
            if enemy.down:
                continue
            detail = self.resolver.resolve("enemy_turn", enemy, self.players)
            log.append(f"{enemy.name} 行动")
            if isinstance(detail, dict) and detail.get("log"):
                log.extend(detail["log"])
            if all(player.down for player in self.players):
                return

    def _check_combat_outcome(self, log):
        """胜负判定：全体玩家倒地判负；击败 Boss 或敌人全灭判胜。"""
        if all(player.down for player in self.players):
            self.phase = PHASE_OVER
            self.outcome = OUTCOME_LOSE
            self.current_seat = None
            log.append("全体玩家倒地，战斗失败")
            return True
        if not self.enemies:
            return False
        boss = next((enemy for enemy in self.enemies if enemy.boss), None)
        if boss is None:
            if not all(enemy.down for enemy in self.enemies):
                return False
            message = "敌人全灭，战斗胜利"
        else:
            if not boss.down:
                return False
            message = "击败 Boss，战斗胜利"
        self.phase = PHASE_OVER
        self.outcome = OUTCOME_WIN
        self.current_seat = None
        log.append(message)
        return True

    def _enemy_by_index(self, index):
        if not isinstance(index, int) or isinstance(index, bool):
            raise SessionError(f"attack 需要指定目标：{index}")
        if not 0 <= index < len(self.enemies):
            raise SessionError(f"敌人不存在：{index}")
        enemy = self.enemies[index]
        if enemy.down:
            raise SessionError(f"目标已倒地：{index}")
        return enemy

    def _advance_turn(self):
        seats = sorted(player.seat for player in self.players if not player.down)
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

        remaining = self.move_points.get(player.seat, 0)
        cost = 0
        position = self._position(player)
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
            if cost > remaining:
                raise SessionError(f"移动力不足：需要 {cost}，剩余 {remaining}")
            position = target

        player.x, player.y = position
        self.move_points[player.seat] = remaining - cost
        return self._broadcast([f"{player.name} 移动到 {position}"])

    @staticmethod
    def _position(player):
        return (player.x, player.y)

    def _broadcast(self, log):
        self.log.extend(log)
        return {
            "type": "broadcast",
            "chapter": self.chapter_id,
            "phase": self.phase,
            "side": self.active_side,
            "current_seat": self.current_seat,
            "outcome": self.outcome,
            "players": [self._player_view(player) for player in self.players],
            "enemies": [
                self._enemy_view(index, enemy)
                for index, enemy in enumerate(self.enemies)
            ],
            "log": list(log),
        }

    def _enemy_view(self, index, enemy):
        return {
            "index": index,
            "name": enemy.name,
            "hp": enemy.hp,
            "max_hp": enemy.max_hp,
            "boss": enemy.boss,
            "down": enemy.down,
        }

    def _player_view(self, player):
        return {
            "seat": player.seat,
            "name": player.name,
            "pos": list(self._position(player)),
            "hp": player.hp,
            "max_hp": player.max_hp,
            "move_points": self.move_points.get(player.seat, 0),
            "downed": player.down,
        }
