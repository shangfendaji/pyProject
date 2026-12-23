"""对局状态机：初始化、探索阶段与战斗阶段（纯模型，不依赖 pygame / socket）。

编排一局游戏的回合轮转：按 seat 序轮流行动，当前玩家每回合「移动 + 1 行动」；
移动遵守地形（阻挡不可入、困难地形多耗 1 移动力），调查调查点触发事件。
事件产生战斗时进入战斗阶段：玩家团队先手，全队行动完由敌人行动，双方交替；
击败 Boss（或清空无 Boss 遭遇战的敌人）后清敌回探索，全员从撤离点撤离才过关，
未撤离的存活玩家全体倒地则判负。
角色用 game.character.PlayerCharacter，事件结算由 EventEngine 完成，
命中/伤害/敌人 AI 等战斗结算通过 resolver 注入（见 docs/specs/shangfendaji/网络与主循环.md）。
"""

from __future__ import annotations

from dataclasses import dataclass

from game import config
from game.board import Cell, MARKER_EXIT
from game.combat import CombatError
from game.enemy import choose_target, pathfind

PHASE_EXPLORE = "探索阶段"
PHASE_COMBAT = "战斗阶段"
PHASE_OVER = "结束阶段"

OUTCOME_WIN = "胜利"
OUTCOME_LOSE = "失败"

SIDE_PLAYERS = "玩家"
SIDE_ENEMIES = "敌人"


@dataclass
class EnemyState:
    """战斗中的敌人实体：身份、血量与地图坐标/移动力。

    新字段都有默认值以兼容旧的手工构造；正常出场由 session 摆放并赋予坐标。
    命中/伤害由 resolver 落地（改 hp），命中与视线由选择/结算器校验。
    """

    name: str
    hp: int
    max_hp: int
    boss: bool = False
    x: int | None = None
    y: int | None = None
    move_points: int = 0

    @property
    def down(self):
        return self.hp <= 0


class SessionError(RuntimeError):
    """非法指令：违反回合、地形或阶段约束。"""


# 非检定事件的单段结果弹窗：kind -> (结论标签, 是否正面)。
# 与 check 事件的结果弹窗共用一套视图形状，只是没有骰点。
EVENT_POPUP_LABELS = {
    "reward": ("奖励", True),
    "trap": ("陷阱", False),
    "combat": ("遭遇", False),
}


class GameSession:
    """一局游戏的状态机。"""

    def __init__(self, chapter_id, cells, players, event_engine=None, resolver=None, rng=None):
        self.chapter_id = chapter_id
        self.cells = dict(cells)
        self.players = list(players)
        self.event_engine = event_engine
        self.resolver = resolver
        self.rng = rng
        bind_cells = getattr(resolver, "bind_cells", None)
        if callable(bind_cells):
            bind_cells(self.cells)
        self.phase = PHASE_EXPLORE
        self.log = []
        self.enemies = []
        self.active_side = SIDE_PLAYERS
        self.outcome = None
        # 下一章接口：单图结算时为 None；多图版本由外部写入章节 ID。
        self.next_chapter = None

        # 移动力与事件消耗由状态机持有，不写进 PlayerCharacter 的持久字段。
        self.move_points = {}
        self.consumed_events = set()

        # v1.4 两段式检定：check 事件触发后停在这里，等触发者 confirm_check。
        self.pending_check = None
        # 第二段掷骰后的结果（结果弹窗数据源，形状同 ``event_result``）；
        # 所有人「确定」后由界面层调用 clear_pending_result 清掉。
        self.pending_result = None

        # v1.3 撤离过关：从 cells.markers 提取撤离点坐标集合。
        self.exit_points: set[tuple[int, int]] = {
            pos for pos, cell in self.cells.items()
            if MARKER_EXIT in cell.markers
        }
        # 无 Boss 章节：boss_defeated 初始即 True（过关直接走全员撤离）。
        # 三态推断：True=有 Boss 章节 → boss_defeated=False；
        #           False=无 Boss 章节 → boss_defeated=True；
        #           None=未知（event_engine=None）→ 保守 False，待 _enter_combat 时补充。
        scan_result = self._scan_boss_presence()
        if scan_result is True:
            self.has_boss_chapter = True
            self.boss_defeated = False
        elif scan_result is False:
            self.has_boss_chapter = False
            self.boss_defeated = True
        else:  # None
            self.has_boss_chapter = False  # 占位，待 _enter_combat 更新
            self.boss_defeated = False     # 保守 False

        # 回合轮转跳过 evacuated 玩家。
        self.current_seat = min(self._active_seats(), default=None)
        self._start_turn()

    def _current_player(self):
        for player in self.players:
            if player.seat == self.current_seat:
                return player
        return None

    def _require_current_player(self):
        player = self._current_player()
        if player is None or player.down or player.evacuated:
            raise SessionError("当前没有可行动的玩家")
        return player

    def _scan_boss_presence(self) -> bool | None:
        """扫描章节事件定义中是否出现 Boss 敌人。

        返回 True=有 Boss 章节；False=无 Boss 章节；None=未知（event_engine=None
        或事件列表为空，此时保守不自动置 boss_defeated=True，待后续进入战斗时推断）。
        """
        if self.event_engine is None:
            return None
        events = getattr(self.event_engine, "events", None)
        if not events:
            return None
        for definition in events.values():
            if definition.get("kind") != "combat":
                continue
            effect = definition.get("effect", {})
            spawn = effect.get("spawn", [])
            if isinstance(spawn, str):
                names = [spawn]
            elif isinstance(spawn, list):
                names = [
                    e if isinstance(e, str) else e.get("name", "")
                    for e in spawn
                ]
            else:
                continue
            for name in names:
                template = config.ENEMIES.get(name)
                if template and template.get("boss", False):
                    return True
        return False

    # ---- 有效玩家抽象（消除 duplicated code + shotgun surgery） ----

    def _alive_players(self) -> list:
        """未撤离的玩家（含倒地者）——敌人 AI 选目标、寻路障碍、回合轮转、
        事件结算（已撤离者完全退出对局）共用。"""
        return [p for p in self.players if not p.evacuated]

    def _active_seats(self) -> list[int]:
        """未撤离且未倒地的玩家 seat（回合轮转 + 探索阶段起始 current_seat）。"""
        return sorted(
            p.seat for p in self.players if not p.down and not p.evacuated
        )

    def _start_turn(self):
        """回合开始：恢复体力/魔力、重置当前玩家的移动力、清除已行动标志。

        恢复量按 spec v1.4：体力 `力量//4+1`、魔力 `1`，两者都不超过上限。
        """
        self.acted = False
        player = self._current_player()
        if player is not None:
            player.restore_stamina(player.attributes["力量"] // 4 + 1)
            player.restore_mana(1)
            self.move_points[player.seat] = player.move

    def _continue_turn(self):
        """延续同一玩家的回合（进战斗、战斗结束回探索）：只重置移动力，不重复恢复资源。"""
        self.acted = False
        player = self._current_player()
        if player is not None:
            self.move_points[player.seat] = player.move

    def step(self, intent):
        """处理一条玩家意图，返回广播给所有客户端的结果。"""
        if self.phase == PHASE_OVER:
            raise SessionError("对局已结束")
        # 结果弹窗「确定」：纯展示数据，任何阶段、任何玩家都能收起，不推进回合。
        if intent.get("type") == "action" and intent.get("action") == "ack_result":
            self.clear_pending_result()
            return self._broadcast([])
        if self.phase == PHASE_COMBAT:
            return self._step_combat(intent)
        return self._step_explore(intent)

    def snapshot(self):
        """当前对局快照（不结算指令），形状与 step 返回的广播一致。"""
        return self._broadcast([])

    def _step_explore(self, intent):
        kind = intent.get("type")
        # 两段式检定中间态：确认推进；end_turn 视为放弃（防止客户端未实现
        # 确认入口时整局卡死）；其余指令一律拒绝。
        if self.pending_check is not None:
            if kind == "action" and intent.get("action") == "confirm_check":
                return self._handle_confirm_check()
            if kind == "end_turn":
                return self._cancel_pending_check()
            raise SessionError("有检定等待确认，请先确认")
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
        if action == "confirm_check":
            return self._handle_confirm_check()
        if action == "investigate":
            return self._handle_investigate(player)
        if action in ("heal", "revive"):
            return self._handle_resolve(
                player, action, intent.get("target"), self._finish_turn
            )
        if action in ("skill", "spell"):
            return self._handle_use_ability(
                player, action, intent, self._finish_turn
            )
        if action == "evacuate":
            return self._handle_evacuate(player)
        if action == "attack":
            raise SessionError("探索阶段不能攻击")
        raise SessionError(f"未知行动：{action}")

    def _event_is_check(self, event_id) -> bool:
        """事件引擎是否把该事件判定为两段式 check。

        事件引擎是可注入的协作对象，测试替身不必实现全部接口，因此可选调用。
        """
        checker = getattr(self.event_engine, "is_check", None)
        return bool(checker(event_id)) if callable(checker) else False

    def _handle_investigate(self, player):
        position = self._position(player)
        cell = self.cells.get(position)
        if cell is None or not cell.event_id:
            raise SessionError(f"此处没有可调查的调查点：{position}")
        if cell.event_id in self.consumed_events:
            raise SessionError(f"调查点已调查过：{cell.event_id}")
        if self.event_engine is None:
            raise SessionError("事件引擎未接入")

        # 两段式检定：check 事件先进入待确认中间态，不掷骰也不标记消耗。
        if self._event_is_check(cell.event_id):
            definition = self.event_engine.get(cell.event_id)
            title = definition.get("title", cell.event_id)
            self.pending_result = None
            self.pending_check = {
                "event_id": cell.event_id,
                "trigger_seat": player.seat,
                "title": title,
                "description": definition.get("description", ""),
            }
            return self._broadcast([
                f"{player.name} 调查了 {position}",
                f"「{title}」需要检定，等待 {player.name} 确认…",
            ])

        result = self.event_engine.run(
            cell.event_id,
            trigger=player,
            party=self._alive_players(),
            consumed=self.consumed_events,
        )
        if result is None:
            raise SessionError(f"事件已结算过：{cell.event_id}")

        log = [f"{player.name} 调查了 {position}"]
        if result.message:
            log.append(result.message)

        enemies = (result.spawn_request or {}).get("enemies") or []
        if enemies:
            log.extend(self._enter_combat(enemies, position))
            if self.phase == PHASE_COMBAT:
                self._set_event_popup(result, player.seat)
                log.append("进入战斗阶段")
                return self._broadcast(log)
        self._set_event_popup(result, player.seat)
        return self._finish_turn(log)

    def _set_event_popup(self, result, seat):
        """奖励 / 陷阱 / 遭遇事件弹单段结果弹窗；其余事件清空残留弹窗。

        放在结算成功之后调用，战斗进不了场（摆位失败）时不会留下错误弹窗。
        """
        if result.kind in EVENT_POPUP_LABELS:
            self.pending_result = self._event_popup_view(result, seat)
        else:
            self.pending_result = None

    @staticmethod
    def _amounts_truncated(result):
        """实际增减量是否被 HP 上下限截断（截断时原文数值已失真，不再输出）。"""
        if result.heal_applied and result.heal_applied != result.heal:
            return True
        if result.damage_applied and result.damage_applied != result.damage:
            return True
        return False

    def _handle_confirm_check(self):
        """两段式检定第二段：触发者确认后掷骰并结算，然后结束回合。

        第一段只记录 pending_check（不掷骰、不标记 consumed）；这里才真正
        调用事件引擎，因此「触发者未确认前不掷骰」在模型层可验证。
        """
        pending = self.pending_check
        if pending is None:
            raise SessionError("当前没有等待确认的检定")
        if self.event_engine is None:
            raise SessionError("事件引擎未接入")
        player = self._require_current_player()
        if player.seat != pending["trigger_seat"]:
            raise SessionError(
                f"只有触发者可以确认检定：seat {pending['trigger_seat']}"
            )

        result = self.event_engine.run(
            pending["event_id"],
            trigger=player,
            party=self._alive_players(),
            consumed=self.consumed_events,
        )
        if result is None:
            self.pending_check = None
            raise SessionError(f"事件已结算过：{pending['event_id']}")

        log = [f"{player.name} 确认了检定"]
        log.extend(self._check_detail_log(result))
        enemies = (result.spawn_request or {}).get("enemies") or []
        if enemies:
            # 进战斗若抛错，中间态保留，触发者可以重试确认。
            log.extend(self._enter_combat(enemies, self._position(player)))
        self.pending_result = self._check_popup_view(pending, result)
        self.pending_check = None
        if enemies and self.phase == PHASE_COMBAT:
            log.append("进入战斗阶段")
            return self._broadcast(log)
        return self._finish_turn(log)

    def _check_popup_view(self, pending, result):
        """结果弹窗的数据源：骰点 / 结论 / 结果文字（形状同 ``event_result``）。

        文字与日志保持同一条诚实规则：大成功 / 大失败或数值被上下限截断时，
        分支原文的数值已失真，改为只报实际增减量。
        """
        roll = None
        if result.natural is not None:
            modifier = result.modifier or 0
            roll = {
                "die": "d20",
                "value": result.natural,
                "modifier": modifier,
                "total": result.natural + modifier,
                "dc": result.dc,
            }
            if result.attribute:
                roll["attribute"] = result.attribute
        success = result.success
        if success is None and result.natural is not None:
            success = result.natural + (result.modifier or 0) >= (result.dc or 0)
        if result.critical == "大成功":
            outcome, label = "critical_success", "大成功"
        elif result.critical == "大失败":
            outcome, label = "critical_failure", "大失败"
        elif success:
            outcome, label = "success", "成功"
        else:
            outcome, label = "failure", "失败"
        text = result.message
        if result.critical or self._amounts_truncated(result):
            text = "；".join(self._applied_lines(result))
        return {
            "event_id": pending["event_id"],
            "title": pending.get("title", ""),
            "trigger_seat": pending.get("trigger_seat"),
            "roll": roll,
            "success": bool(success),
            "outcome": outcome,
            "outcome_label": label,
            "text": text,
        }

    def _event_popup_view(self, result, seat):
        """非检定事件（奖励 / 陷阱）的单段结果弹窗：没有骰点，只给结论与效果。

        文字沿用检定的诚实规则：数值被 HP 上下限截断时，分支原文数值已失真，
        改为只报实际增减量。
        """
        label, positive = EVENT_POPUP_LABELS.get(result.kind, ("事件", True))
        text = result.message
        if result.kind == "combat":
            summary = self._spawn_summary(result)
            if summary:
                text = f"{text}（{summary}）" if text else summary
        elif self._amounts_truncated(result):
            text = "；".join(self._applied_lines(result))
        return {
            "event_id": result.event_id,
            "title": result.title,
            "trigger_seat": seat,
            "roll": None,
            "success": positive,
            "outcome": result.kind,
            "outcome_label": label,
            "text": text,
        }

    @staticmethod
    def _spawn_summary(result):
        """遭遇弹窗的敌情摘要：``杂兵×2、射手×1``（同名合并，保持出场顺序）。"""
        names = [
            item.get("name") if isinstance(item, dict) else item
            for item in (result.spawn_request or {}).get("enemies") or []
        ]
        counts: dict[str, int] = {}
        for name in names:
            if name:
                counts[name] = counts.get(name, 0) + 1
        return "、".join(f"{name}×{count}" for name, count in counts.items())

    def _applied_lines(self, result):
        """实际增减量（受 HP 上下限约束）的日志行，供结果弹窗与结算日志共用。"""
        lines = []
        for seat, amount in (result.heal_applied or result.heal).items():
            target = self._player_by_seat(seat)
            name = target.name if target is not None else f"seat {seat}"
            lines.append(f"{name} 实际恢复 {amount} 点 HP")
        for seat, amount in (result.damage_applied or result.damage).items():
            target = self._player_by_seat(seat)
            name = target.name if target is not None else f"seat {seat}"
            lines.append(f"{name} 实际受到 {amount} 点伤害")
        return lines

    def clear_pending_result(self):
        """关闭结果弹窗（所有人「确定」后由界面层调用）：只清展示数据，不动回合。"""
        self.pending_result = None

    def _check_detail_log(self, result):
        """把检定的掷骰明细与实际数值写成可核对的日志。

        大成功/大失败时不输出分支原文(message)，因为原文里的数值没有翻倍，
        与真实结算矛盾；改为只报实际数值。实际值取 heal_applied /
        damage_applied（受 HP 上限/下限约束），而不是分支名义值。
        """
        lines = []
        if result.natural is not None:
            if result.critical:
                lines.append(f"{result.critical}（d20={result.natural}，无视修正）")
            else:
                modifier = result.modifier or 0
                total = result.natural + modifier
                lines.append(
                    f"d20={result.natural} + 调整 {modifier:+d} = {total} "
                    f"对抗 DC {result.dc}"
                )
        if result.message and not result.critical and not self._amounts_truncated(result):
            lines.append(result.message)
        lines.extend(self._applied_lines(result))
        return lines

    def _cancel_pending_check(self):
        """放弃待确认的检定：不掷骰、不标记消耗，直接结束当前回合。

        存在意义是防死锁——若客户端没有实现确认入口，玩家仍能用 end_turn
        跳过，事件保留为可再次调查。
        """
        if self.pending_check is None:
            raise SessionError("当前没有等待确认的检定")
        player = self._require_current_player()
        event_id = self.pending_check["event_id"]
        self.pending_check = None
        self.pending_result = None
        return self._finish_turn([f"{player.name} 暂时放弃了检定：{event_id}"])

    def _handle_use_ability(self, player, action, intent, finish):
        """使用技能/法术：解析目标 → resolver 结算 → 消耗本次行动。

        伤害类必须指定 `target`（敌人下标，仅战斗阶段）；治疗类用
        `target_seat` 指定队友；`target_self` 条目（如「回气」）忽略目标。
        """
        if self.resolver is None:
            raise SessionError("战斗结算未接入")
        meta = config.ABILITY_ACTIONS[action]
        label = meta["label"]
        ability_id = intent.get(meta["id_key"])
        if not ability_id:
            raise SessionError(f"{action} 需要指定技能/法术 id")
        entry = config.ability_entry(action, ability_id)
        if entry is None:
            raise SessionError(f"未知{label}：{ability_id}")

        if entry.get("target_self"):
            target = player
        elif entry["kind"] == "damage":
            if self.phase != PHASE_COMBAT:
                raise SessionError("探索阶段没有可攻击的敌人")
            target_index = intent.get("target")
            if not isinstance(target_index, int) or isinstance(target_index, bool):
                raise SessionError(f"{label}需要指定目标敌人：{target_index}")
            target = self._enemy_by_index(target_index)
        else:
            seat = intent.get("target_seat")
            target = self._player_by_seat(seat)
            if target is None:
                raise SessionError(f"{label}需要指定目标队友：{seat}")
            if target.evacuated:
                raise SessionError(f"目标已撤离：{seat}")

        return self._resolve_and_log(
            f"{player.name} 使用了{label} {entry['name']}",
            finish,
            lambda: self.resolver.resolve(action, player, target, ability_id),
        )

    def _handle_evacuate(self, player):
        """v1.3 撤离行动：玩家在撤离点格 + Boss 已击败 → 标记 evacuated。

        过关条件：Boss 已击败 且 所有未倒地玩家均已 evacuated。
        """
        position = self._position(player)
        if position not in self.exit_points:
            raise SessionError(f"此处不是撤离点：{position}")
        if player.evacuated:
            raise SessionError(f"{player.name} 已撤离")
        if player.down:
            raise SessionError(f"倒地玩家无法撤离，请先复活")

        if not self.boss_defeated:
            raise SessionError("Boss 未击败，无法撤离")

        # 倒地队友必须被复活并一起撤离。若允许最后一名可行动玩家丢下队友撤离，
        # 场上将无人能执行复活，形成无法完成的死局；因此提前拒绝、不消耗行动。
        has_downed_ally = any(
            other is not player and other.down and not other.evacuated
            for other in self.players
        )
        has_other_active = any(
            other is not player and not other.down and not other.evacuated
            for other in self.players
        )
        if has_downed_ally and not has_other_active:
            raise SessionError("仍有倒地队友未复活，无法撤离")

        player.evacuated = True
        log = [f"{player.name} 从撤离点撤离"]

        # v1.3 过关判定：所有玩家（含倒地者）都已撤离才算全员撤离。
        # 倒地未复活者不算已撤离，必须被复活后再从撤离点离开。
        if self.players and all(p.evacuated for p in self.players):
            self.phase = PHASE_OVER
            self.outcome = OUTCOME_WIN
            self.current_seat = None
            log.append("全员撤离，关卡通过！")
            return self._broadcast(log)

        # 还有未撤离且未倒地的玩家：换人继续。
        self._advance_turn()
        return self._broadcast(log)

    def _enter_combat(self, enemy_names, origin=None):
        """按 spawn_request 摆放敌人；成功至少生成一个才进入战斗阶段。

        每个生成项可以是敌人名字符串、仅含 name 的等价对象，或 Boss 的
        `{"name": ..., "position": [x, y]}`（position 可省略）。只有 Boss 可以提供
        position；普通敌人对象带 position 会被拒绝。固定位置越界或落在阻挡地形
        抛 SessionError；固定位置已被占据时回退到螺旋空位并记日志。
        返回摆放过程的日志（不进入战斗阶段时不改阶段与当前玩家）。
        """
        # 动态推断：三态 scan_result=None 时，根据实际 spawn 推断。
        # 发现 Boss → 置 False；spawn 遍历完也没 Boss → 置 True。
        if not self.has_boss_chapter and self.boss_defeated is False:
            found_boss = False
            for item in enemy_names:
                name = item if isinstance(item, str) else item.get("name", "")
                template = config.ENEMIES.get(name) if name else None
                if template and template.get("boss", False):
                    found_boss = True
                    break
            if found_boss:
                self.has_boss_chapter = True
                self.boss_defeated = False
            else:
                # scan 未知 + spawn 也无 Boss → 推断为无 Boss 章节
                self.boss_defeated = True

        if origin is None:
            origin = self._position(self._require_current_player())
        origin = (int(origin[0]), int(origin[1]))
        # 已撤离玩家不占格；其 x/y 仅保留作档案展示，不得影响出场空位。
        occupied = {
            self._position(player)
            for player in self.players
            if not player.evacuated
        }
        occupied |= self.exit_points  # v1.3: 撤离点格永不被敌人占据
        placed = []
        spawn_log = []

        for entry in enemy_names:
            name, requested, template = self._parse_spawn_entry(entry)
            requested_position = None
            if requested is not None:
                requested_position = self._validate_boss_position(
                    name, requested, template
                )

            position = requested_position
            if position is not None and position in occupied:
                spawn_log.append(
                    f"{name} 的指定位置 {list(position)} 已被占据，回退到就近的空位"
                )
                position = None
            if position is None:
                position = self._find_spawn_cell(origin, occupied)
            if position is None:
                spawn_log.append(
                    f"空位不足：{name} 无法摆放，本次只生成 {len(placed)} 个敌人"
                )
                break
            placed.append(self._make_enemy(name, position[0], position[1]))
            occupied.add(position)

        self.enemies = placed
        if placed:
            self.phase = PHASE_COMBAT
            self.active_side = SIDE_PLAYERS
            # 进战斗是同一玩家回合的延续：只重置移动力，不重复恢复体力/魔力。
            self.move_points.clear()
            self._continue_turn()
        return spawn_log

    def _parse_spawn_entry(self, entry):
        """把一个 spawn_request 项解析为 (name, requested_position, template)。"""
        if isinstance(entry, str):
            name = entry
            requested = None
        elif isinstance(entry, dict):
            name = entry.get("name")
            requested = entry.get("position")
            if not isinstance(name, str) or not name:
                raise SessionError(f"敌人配置缺少名字：{entry!r}")
        else:
            raise SessionError(f"敌人配置格式错误：{entry!r}")
        template = config.ENEMIES.get(name)
        if template is None:
            raise SessionError(f"未知敌人：{name}")
        if isinstance(entry, dict) and not template.get("boss", False):
            # 事件层允许普通敌人用 {"name": ...} 等价写法；只有指定坐标才非法。
            if "position" in entry:
                raise SessionError(f"只有 Boss 可以指定出场坐标：{name}")
        return name, requested, template

    def _validate_boss_position(self, name, requested, template):
        if not template.get("boss", False):
            raise SessionError(f"只有 Boss 可以指定出场坐标：{name}")
        if (
            not isinstance(requested, (list, tuple))
            or len(requested) != 2
            or any(type(coordinate) is not int for coordinate in requested)
        ):
            raise SessionError(f"敌人位置格式错误：{name} {requested!r}")
        position = (requested[0], requested[1])
        cell = self.cells.get(position)
        if cell is None:
            raise SessionError(f"敌人位置越界：{name} {list(position)}")
        if cell.terrain == config.TERRAIN_BLOCKED:
            raise SessionError(f"敌人位置是阻挡地形：{name} {list(position)}")
        if position in self.exit_points:
            raise SessionError(f"敌人位置是撤离点：{name} {list(position)}")
        return position

    @staticmethod
    def _ring_positions(origin, radius):
        """曼哈顿半径 ring 上的格子，从正上方起顺时针枚举。"""
        x, y = origin
        yield (x, y - radius)
        if radius == 0:
            return
        for offset in range(1, radius + 1):
            yield (x + offset, y - radius + offset)
        for offset in range(1, radius + 1):
            yield (x + radius - offset, y + offset)
        for offset in range(1, radius + 1):
            yield (x - offset, y + radius - offset)
        for offset in range(1, radius):
            yield (x - radius + offset, y - offset)

    def _find_spawn_cell(self, origin, occupied):
        """从原点向外找最近的空可通行格；只看 cells 中非阻挡且未被占据的格。"""
        if not self.cells:
            return None
        max_radius = max(
            abs(x - origin[0]) + abs(y - origin[1]) for x, y in self.cells
        )
        for radius in range(max_radius + 1):
            for position in self._ring_positions(origin, radius):
                if position in occupied:
                    continue
                cell = self.cells.get(position)
                if cell is None or cell.terrain == config.TERRAIN_BLOCKED:
                    continue
                return position
        return None

    @staticmethod
    def _make_enemy(name, x=None, y=None):
        template = config.ENEMIES.get(name)
        if template is None:
            raise SessionError(f"未知敌人：{name}")
        hp = template["hp"]
        return EnemyState(
            name=name,
            hp=hp,
            max_hp=hp,
            boss=template.get("boss", False),
            x=x,
            y=y,
            move_points=int(template.get("move", 0)),
        )

    def _handle_resolve(self, player, action, target_seat, finish):
        if self.resolver is None:
            raise SessionError("战斗结算未接入")
        target = self._player_by_seat(target_seat)
        if target is None:
            raise SessionError(f"{action} 需要指定目标：{target_seat}")
        if target.evacuated:
            raise SessionError(f"目标已撤离：{target_seat}")
        if action == "revive" and not target.down:
            raise SessionError(f"复活目标未倒地：{target_seat}")

        return self._resolve_and_log(
            f"{player.name} 执行了 {action}",
            finish,
            lambda: self.resolver.resolve(action, player, target),
        )

    def _resolve_and_log(self, header, finish, call):
        """执行一次 resolver 调用并统一拼日志与收尾。

        `call` 是零参可调用；resolver 抛出的 CombatError 在这里转成
        SessionError，与射程/资源等玩家操作错误走同一条错误通道。
        """
        try:
            detail = call()
        except CombatError as exc:
            raise SessionError(str(exc)) from exc
        log = [header]
        if isinstance(detail, dict) and detail.get("log"):
            log.extend(detail["log"])
        return finish(log)

    def _end_turn(self):
        player = self._require_current_player()
        log = [f"{player.name} 结束回合"]
        if self._check_explore_outcome(log):
            return self._broadcast(log)
        self._advance_turn()
        return self._broadcast(log)

    def _finish_turn(self, log):
        """行动用完即换人（探索阶段；战斗阶段走 _finish_combat_turn）。"""
        if self._check_explore_outcome(log):
            return self._broadcast(log)
        self._advance_turn()
        return self._broadcast(log)

    def _check_explore_outcome(self, log):
        """探索阶段判负：所有未撤离玩家均已倒地 → 结束对局。

        战斗阶段的同类判定在 `_check_combat_outcome`；探索阶段的陷阱与检定
        伤害同样可能放倒全队，若不在回合收尾时判负，current_seat 会被置空
        而阶段仍停在探索，对局永久卡死。
        """
        alive = self._alive_players()
        if alive and all(player.down for player in alive):
            self.phase = PHASE_OVER
            self.outcome = OUTCOME_LOSE
            self.current_seat = None
            log.append("全体玩家倒地，对局失败")
            return True
        return False

    # ---- 战斗阶段 ----

    def _step_combat(self, intent):
        if self.pending_check is not None:
            # 正常流程不会出现（检定只在探索阶段产生）；防御注入的异常状态。
            raise SessionError("有检定等待确认，请先确认")
        kind = intent.get("type")
        if kind == "move":
            return self._handle_move(intent)  # 移动不换人（可继续 attack）
        if kind == "action":
            player = self._require_current_player()
            action = intent.get("action")
            if self.acted:
                raise SessionError("本回合已行动，请先结束回合")
            if action == "attack":
                return self._handle_attack(player, intent.get("target"))
            if action in ("heal", "revive"):
                return self._handle_resolve(
                    player, action, intent.get("target"), self._mark_acted
                )
            if action in ("skill", "spell"):
                return self._handle_use_ability(
                    player, action, intent, self._mark_acted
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
        return self._resolve_and_log(
            f"{player.name} 攻击了 {enemy.name}",
            self._mark_acted,
            lambda: self.resolver.resolve("attack", player, enemy),
        )

    def _finish_combat_turn(self, log):
        """玩家显式结束回合：换下一名存活玩家；全队行动完由敌人行动，再回到玩家侧。"""
        if self._check_combat_outcome(log):
            return self._broadcast(log)
        if not self._advance_player_turn():
            self._run_enemy_round(log)
            if not self._check_combat_outcome(log):
                self._begin_player_round()
        return self._broadcast(log)

    def _mark_acted(self, log):
        """战斗阶段行动完成（攻击/治疗/复活/技能法术）：标记已行动，不自动换人。

        `_check_combat_outcome` 可能在这里把阶段切回探索并追加日志，
        因此必须先调用它、再统一广播。
        """
        self.acted = True
        self._check_combat_outcome(log)
        return self._broadcast(log)

    def _advance_player_turn(self):
        """玩家侧换人；本回合已无人可行动时返回 False 并让出 current_seat。"""
        seats = self._active_seats()
        if self.current_seat in seats:
            index = seats.index(self.current_seat)
            if index + 1 < len(seats):
                self.current_seat = seats[index + 1]
                self._start_turn()
                return True
        self.current_seat = None
        return False

    def _begin_player_round(self):
        seats = self._active_seats()
        self.current_seat = seats[0] if seats else None
        self.active_side = SIDE_PLAYERS
        self._start_turn()

    def _run_enemy_round(self, log):
        """敌人侧行动：重置移动力 → 按需走 BFS 最短路径 → 每个存活敌人一次结算。"""
        if self.resolver is None:
            raise SessionError("战斗结算未接入")
        self.active_side = SIDE_ENEMIES
        alive_players = self._alive_players()
        for enemy in self.enemies:
            if enemy.down:
                continue
            log.extend(self._move_enemy(enemy, alive_players))
            detail = self.resolver.resolve("enemy_turn", enemy, alive_players)
            log.append(f"{enemy.name} 行动")
            if isinstance(detail, dict) and detail.get("log"):
                log.extend(detail["log"])
            if all(player.down for player in alive_players):
                return

    def _enemy_occupied_positions(self, enemy):
        """敌人寻路时不可进入的格：所有未撤离玩家与除自己外的所有敌人（含倒地者）。
        撤离点格也不可进入。
        """
        occupied = {self._position(p) for p in self._alive_players()}
        for other in self.enemies:
            if other is enemy:
                continue
            if other.x is not None and other.y is not None:
                occupied.add((int(other.x), int(other.y)))
        occupied |= self.exit_points
        return occupied

    def _move_enemy(self, enemy, alive_players=None):
        """为一个存活敌人执行移动编排，返回移动日志（不调用 resolver）。

        已在射程与视线内能攻击任一存活玩家时保持原位（随后由选择器按规则
        选目标）；否则用四邻域 BFS 寻找到可达存活玩家的最短路径，朝路径
        最短者（同长取 HP 低、再 seat 小）前进。BFS 只按格数计步，所以
        每次真正进入困难格耗 2 点移动力；移动力不足时停在前一格的当前位置。
        玩家与任何其他实体的格都不可进入，故最多停在目标玩家相邻格。
        撤离点格也不可进入。无坐标的手工旧敌人跳过移动，保持旧测试与旧快照兼容。
        """
        if alive_players is None:
            alive_players = self._alive_players()
        template = config.ENEMIES.get(enemy.name)
        if template is None:
            raise SessionError(f"未知敌人：{enemy.name}")
        enemy.move_points = int(template.get("move", 0))
        if enemy.x is None or enemy.y is None:
            return []
        start = (int(enemy.x), int(enemy.y))
        if choose_target(enemy, alive_players, self.cells) is not None:
            return []

        occupied = self._enemy_occupied_positions(enemy)
        best = None
        for player in alive_players:
            if player.down:
                continue
            goal = self._position(player)
            blocked = set(occupied)
            # pathfind 不允许进入被占终点；目标玩家本身要作为终点才能算出路线，
            # 实际行进循环仍会在进入任何被占格前停下。
            blocked.discard(goal)
            path = pathfind(self.cells, start, goal, blocked)
            if path is None or len(path) <= 1:
                continue
            rank = (len(path), player.hp, player.seat)
            if best is None or rank < best[0]:
                best = (rank, path)
        if best is None:
            return []

        for next_position in best[1][1:]:
            if next_position in occupied:
                break
            cell = self.cells.get(next_position)
            if cell is None:
                break
            step_cost = 2 if cell.terrain == config.TERRAIN_DIFFICULT else 1
            if enemy.move_points < step_cost:
                break
            enemy.x, enemy.y = next_position
            enemy.move_points -= step_cost
        if (enemy.x, enemy.y) == start:
            return []
        return [
            f"{enemy.name} 从 {start} 移动到 {(enemy.x, enemy.y)}，"
            f"剩余移动力 {enemy.move_points}"
        ]

    def _check_combat_outcome(self, log):
        """v1.3 战斗阶段胜负判定。

        与过关条件解耦：
        - 未撤离的存活玩家全体倒地 → PHASE_OVER + OUTCOME_LOSE（失败不变）。
        - 无 Boss 的遭遇战以敌人全灭为胜利；Boss 战的胜利条件是 Boss 倒地，
          其余杂兵仍存活也立即结束战斗。
        - 胜利后清空 enemies + 回 PHASE_EXPLORE；Boss 战置 boss_defeated=True，
          无 Boss 遭遇战不改该标志。返回 True 表示阶段已转换。

        过关判定只在 evacuate action 里触发：Boss 已击败 + 所有存活玩家均已撤离。
        """
        alive_players = self._alive_players()
        if alive_players and all(player.down for player in alive_players):
            self.phase = PHASE_OVER
            self.outcome = OUTCOME_LOSE
            self.current_seat = None
            log.append("全体玩家倒地，战斗失败")
            return True

        if not self.enemies:
            return False
        boss = next((enemy for enemy in self.enemies if enemy.boss), None)
        if boss is not None:
            if not boss.down:
                return False
            self.boss_defeated = True
            log.append("击败 Boss，返回探索阶段")
        else:
            if not all(enemy.down for enemy in self.enemies):
                return False
            log.append("敌人全灭，返回探索阶段")

        self.enemies = []
        self.phase = PHASE_EXPLORE
        # 回合按正常座位序继续轮转（spec v1.3）：
        # 保留战斗结束时的 current_seat，若该玩家已倒下/撤离则顺延到下一位。
        active = self._active_seats()
        if self.current_seat not in active:
            self.current_seat = min(active, default=None)
        # 同一玩家的回合延续，不重复恢复体力/魔力。
        self._continue_turn()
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
        seats = self._active_seats()
        if not seats:
            self.current_seat = None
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
        occupied = {
            self._position(other)
            for other in self.players
            if other is not player and not other.evacuated
        }
        enemy_positions = {
            (int(e.x), int(e.y))
            for e in self.enemies
            if e.x is not None and e.y is not None and not e.down
        }
        # 只有活敌人占格（PR #62 spec：死敌人尸体格不占格、可停留）
        occupied |= enemy_positions
        cost = 0
        position = self._position(player)
        last_index = len(path) - 1
        for index, step in enumerate(path):
            target = (step[0], step[1])
            if abs(target[0] - position[0]) + abs(target[1] - position[1]) != 1:
                raise SessionError(f"只能走到相邻格：{position} -> {target}")
            cell = self.cells.get(target)
            if cell is None:
                raise SessionError(f"目标格在地图外：{target}")
            if cell.terrain == config.TERRAIN_BLOCKED:
                raise SessionError(f"阻挡地形不可进入：{target}")
            if target in occupied:
                if index == last_index:
                    raise SessionError(f"目标格已被占据：{target}")
                if target in enemy_positions:
                    # 活敌人中间格：困难地形价 2 点（PR #62 spec）
                    step_cost = 2
                else:
                    # 队友中间格按原地形耗力（PR #62 spec）
                    step_cost = 2 if cell.terrain == config.TERRAIN_DIFFICULT else 1
            else:
                step_cost = 2 if cell.terrain == config.TERRAIN_DIFFICULT else 1
            cost += step_cost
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
            "boss_defeated": self.boss_defeated,
            "next_chapter": self.next_chapter,
            "pending_check": (
                dict(self.pending_check) if self.pending_check else None
            ),
            # 结果弹窗数据源：check 事件与奖励 / 陷阱事件共用，联机端据此同步弹窗。
            "pending_result": (
                dict(self.pending_result) if self.pending_result else None
            ),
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
            "pos": (
                [int(enemy.x), int(enemy.y)]
                if enemy.x is not None and enemy.y is not None
                else None
            ),
            "range": int(config.ENEMIES.get(enemy.name, {}).get("range", 1)),
            "move_points": enemy.move_points,
        }

    def _player_view(self, player):
        return {
            "seat": player.seat,
            "name": player.name,
            "role": player.role,
            "pos": list(self._position(player)) if not player.evacuated else None,
            "hp": player.hp,
            "max_hp": player.max_hp,
            # v1.4 资源：体力（技能消耗）/ 魔力（法术消耗），供 UI 显示。
            "stamina": player.stamina,
            "max_stamina": player.max_stamina,
            "mana": player.mana,
            "max_mana": player.max_mana,
            "move_points": self.move_points.get(player.seat, 0),
            "downed": player.down,
            "evacuated": player.evacuated,
            "range": int(player.weapon_range),
            # v1.4 右信息卡：六大属性与派生值（AC/移动/命中/伤害）；
            # 体力/魔力字段由 #81 在上面给出，不重复写。
            "attributes": dict(player.attributes),
            "ac": player.ac,
            "move": player.move,
            "attack": player.attack,
            "strength": player.strength,
            "hit_bonus": player.hit_bonus,
            "damage_dice": player.damage_dice,
            "weapon_name": player.weapon_name,
        }
