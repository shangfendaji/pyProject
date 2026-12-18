"""调查点事件系统（数据驱动）。

事件用 data/events/ 下 JSON 定义，v1 四类：
- combat  战斗事件：生成敌人，交给 combat / enemy 模块处理。
- reward  奖励事件：给角色或全队加 HP / 装备。
- trap    陷阱事件：给触发者扣 HP。
- check   剧情判定：d20 检定成功 / 失败分支。

本模块只负责：
1. 事件定义加载。
2. 纯函数式执行（接收 ctx，返回 EventResult）。
3. 不实例化敌人对象，只返回 spawn_request dict，由 Host 侧消费。
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from game.character import PlayerCharacter


DATA_EVENTS_DIR = Path(__file__).resolve().parents[2] / "data" / "events"


@dataclass
class EventResult:
    """事件执行返回值。"""
    event_id: str
    title: str
    kind: str
    message: str = ""
    heal: dict[int, int] = field(default_factory=dict)        # seat -> 恢复量
    damage: dict[int, int] = field(default_factory=dict)       # seat -> 扣血量
    grant_weapon: dict[int, str] = field(default_factory=dict) # seat -> 武器名
    spawn_request: list[str] = field(default_factory=list)     # 敌种名列表
    consumed: bool = True                                      # once 事件执行后标记消耗


class EventEngine:
    """加载并执行事件的引擎。

    典型用法：
        engine = EventEngine("chapter1")
        result = engine.run("E_003", trigger=player, party=[...])
    """

    def __init__(
        self,
        chapter: str,
        *,
        events_dir: Path | str | None = None,
        rng: random.Random | None = None,
    ) -> None:
        self.chapter = chapter
        self.events_dir = Path(events_dir) if events_dir else DATA_EVENTS_DIR
        self.rng = rng or random.Random()
        self.events: dict[str, dict[str, Any]] = {}
        self.chapter_name: str = chapter
        self._load()

    # ---- 加载 ----

    def _load(self) -> None:
        path = self.events_dir / f"{self.chapter}.json"
        if not path.exists():
            raise FileNotFoundError(f"事件数据文件不存在：{path}")
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
        self.chapter_name = data.get("name", self.chapter)
        self.events = data.get("events", {})

    def available_ids(self) -> list[str]:
        return list(self.events.keys())

    def get(self, event_id: str) -> dict[str, Any]:
        if event_id not in self.events:
            raise KeyError(f"未知事件：{event_id}")
        return self.events[event_id]

    # ---- 执行 ----

    def run(
        self,
        event_id: str,
        *,
        trigger: PlayerCharacter | None = None,
        party: list[PlayerCharacter] | None = None,
        consumed: set[str] | None = None,
    ) -> EventResult | None:
        """执行事件。once 事件若已在 consumed 集合中则返回 None（视为不可触发）。"""
        definition = self.get(event_id)
        if definition.get("once", True) and consumed is not None and event_id in consumed:
            return None

        party = party or []
        kind = definition["kind"]
        title = definition.get("title", event_id)

        if kind == "combat":
            return self._run_combat(event_id, title, definition)
        if kind == "reward":
            return self._run_reward(event_id, title, definition, trigger, party)
        if kind == "trap":
            return self._run_trap(event_id, title, definition, trigger)
        if kind == "check":
            return self._run_check(event_id, title, definition, trigger)
        raise ValueError(f"未知事件类型：{kind}")

    # ---- 四类事件具体执行 ----

    def _run_combat(
        self, event_id: str, title: str, definition: dict
    ) -> EventResult:
        effect = definition["effect"]
        return EventResult(
            event_id=event_id,
            title=title,
            kind="combat",
            message=effect.get("message", ""),
            spawn_request=list(effect.get("spawn", [])),
            consumed=definition.get("once", True),
        )

    def _run_reward(
        self,
        event_id: str,
        title: str,
        definition: dict,
        trigger: PlayerCharacter | None,
        party: list[PlayerCharacter],
    ) -> EventResult:
        effect = definition["effect"]
        target = effect.get("target", "self")
        heal_val = effect.get("heal", 0)
        weapon = effect.get("grant_weapon")

        heal: dict[int, int] = {}
        grant: dict[int, str] = {}

        if target == "all":
            targets = party
        elif target == "self":
            targets = [trigger] if trigger else []
        else:
            targets = []

        for p in targets:
            if heal_val:
                heal[p.seat] = heal_val
            if weapon and p is not None:
                grant[p.seat] = weapon

        return EventResult(
            event_id=event_id,
            title=title,
            kind="reward",
            message=effect.get("message", ""),
            heal=heal,
            grant_weapon=grant,
            consumed=definition.get("once", True),
        )

    def _run_trap(
        self,
        event_id: str,
        title: str,
        definition: dict,
        trigger: PlayerCharacter | None,
    ) -> EventResult:
        effect = definition["effect"]
        damage_val = effect.get("damage", 0)
        dmg: dict[int, int] = {}
        if trigger is not None and damage_val:
            dmg[trigger.seat] = damage_val
        return EventResult(
            event_id=event_id,
            title=title,
            kind="trap",
            message=effect.get("message", ""),
            damage=dmg,
            consumed=definition.get("once", True),
        )

    def _run_check(
        self,
        event_id: str,
        title: str,
        definition: dict,
        trigger: PlayerCharacter | None,
    ) -> EventResult:
        dc = definition.get("dc", 10)
        # 简单做法：用 trigger 的 attack 作为检定属性
        mod = trigger.attack if trigger else 0
        roll = self.rng.randint(1, 20) + mod
        success = roll >= dc
        branch_key = "on_success" if success else "on_failure"
        branch = definition.get(branch_key, {})
        msg = branch.get("message", "")

        heal: dict[int, int] = {}
        dmg: dict[int, int] = {}
        target = branch.get("target", "self")

        if trigger is not None and target == "self":
            if "heal" in branch:
                heal[trigger.seat] = branch["heal"]
            if "damage" in branch:
                dmg[trigger.seat] = branch["damage"]

        return EventResult(
            event_id=event_id,
            title=title,
            kind="check",
            message=msg,
            heal=heal,
            damage=dmg,
            consumed=definition.get("once", True),
        )

    # ---- 便捷查询 ----

    @staticmethod
    def distance(
        pos1: tuple[int, int], pos2: tuple[int, int]
    ) -> int:
        """曼哈顿距离。"""
        return abs(pos1[0] - pos2[0]) + abs(pos1[1] - pos2[1])
