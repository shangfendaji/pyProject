"""调查点事件系统（数据驱动）。

事件用 data/events/ 下 JSON 定义，v1 四类：
- combat  战斗事件：生成敌人，交给 combat / enemy 模块处理。
- reward  奖励事件：给角色或全队加 HP / 装备。
- trap    陷阱事件：给触发者扣 HP。
- check   剧情判定：d20 检定成功 / 失败分支。

本模块职责：
1. 事件定义加载。
2. 执行事件并落地状态（直接调 PlayerCharacter.heal / take_damage、写 consumed 集合）。
3. 不实例化敌人对象，只返回 spawn_request={"enemies": [...]}，由 Host 侧消费。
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
    heal: dict[int, int] = field(default_factory=dict)           # seat -> 恢复量
    damage: dict[int, int] = field(default_factory=dict)          # seat -> 扣血量
    grant_weapon: dict[int, str] = field(default_factory=dict)    # seat -> 武器名
    spawn_request: dict[str, list[Any]] = field(
        default_factory=lambda: {"enemies": []}
    )
    # enemies 每项形态（两种均可）：
    #   1) "杂兵"            —— 敌种名字符串，摆放逻辑螺旋定位
    #   2) {"name": "Boss", "position": [x, y]}  —— 敌种名 + 指定出场坐标
    # event.py 仅校验 position 是 2 个整数列表；越界/阻挡由消费侧判定
    consumed: bool = True                                        # once 事件执行后标记消耗
    flags_set: list[str] = field(default_factory=list)          # 本次事件应打的 flag 列表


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

    @staticmethod
    def _default_once(definition: dict[str, Any]) -> bool:
        return definition.get("once", True)

    @staticmethod
    def _normalize_flag_list(value: Any) -> list[str]:
        """把 'flag' 或 ['a','b'] 统一成 list[str]；None 或非法返回空列表。"""
        if value is None:
            return []
        if isinstance(value, str):
            return [value]
        if isinstance(value, list):
            return [f for f in value if isinstance(f, str) and f]
        return []

    def _check_flag_gated(
        self, definition: dict[str, Any], flags: set[str] | None
    ) -> bool:
        """检查 flag_gated 前置条件是否满足；无 gated 或 flags=None → 视为满足。"""
        gated = self._normalize_flag_list(definition.get("flag_gated"))
        if not gated:
            return True
        if flags is None:
            return False
        return all(f in flags for f in gated)

    def _collect_top_level_flags(self, definition: dict[str, Any]) -> list[str]:
        """收集事件定义顶层的 flag_set。"""
        return self._normalize_flag_list(definition.get("flag_set"))

    def run(
        self,
        event_id: str,
        *,
        trigger: PlayerCharacter | None = None,
        party: list[PlayerCharacter] | None = None,
        consumed: set[str] | None = None,
        flags: set[str] | None = None,
    ) -> EventResult | None:
        """执行事件并落地状态（HP 增减、consumed 标记）。

        once 事件若已在 consumed 集合中则返回 None。
        flag_gated 条件不满足时也返回 None。
        事件执行后，EventEngine 会直接调用 PlayerCharacter.heal / take_damage，
        并将 event_id 写入 consumed 集合（若 once=True 且集合非 None）。
        EventEngine **只读**外部传入的 flags；flag_set 产出由消费侧落地。
        """
        definition = self.get(event_id)
        once = self._default_once(definition)
        if once and consumed is not None and event_id in consumed:
            return None

        if not self._check_flag_gated(definition, flags):
            return None

        party = party or []
        kind = definition["kind"]
        title = definition.get("title", event_id)

        if kind == "combat":
            result = self._run_combat(event_id, title, definition)
        elif kind == "reward":
            result = self._run_reward(event_id, title, definition, trigger, party)
        elif kind == "trap":
            result = self._run_trap(event_id, title, definition, trigger)
        elif kind == "check":
            result = self._run_check(event_id, title, definition, trigger)
        else:
            raise ValueError(f"未知事件类型：{kind}")

        self._apply(result, party, consumed)
        return result

    def _apply(
        self,
        result: EventResult,
        party: list[PlayerCharacter],
        consumed: set[str] | None,
    ) -> None:
        """将 EventResult 落地：HP 增减 → party 角色；once 标记 → consumed 集合。"""
        by_seat = {p.seat: p for p in party}
        for seat, amt in result.heal.items():
            if seat in by_seat:
                by_seat[seat].heal(amt)
        for seat, amt in result.damage.items():
            if seat in by_seat:
                by_seat[seat].take_damage(amt)
        for seat, weapon_name in result.grant_weapon.items():
            if seat in by_seat:
                by_seat[seat].equip(weapon_name)
        if result.consumed and consumed is not None:
            consumed.add(result.event_id)

    # ---- spawn_request 校验 ----

    @staticmethod
    def _normalize_spawn(raw_spawn: list[Any]) -> list[Any]:
        """校验并标准化 effect.spawn 列表。

        接受两种形态：
          - "敌种名"（str）
          - {"name": "敌种名", "position": [x, y]}（dict），其中 position 必须是 2 个整数
        越界/阻挡地形不在 event.py 校验，由消费侧摆放逻辑结算。
        """
        if not isinstance(raw_spawn, list):
            raise TypeError(
                f"spawn 必须是 list，得到 {type(raw_spawn).__name__}: {raw_spawn!r}"
            )
        normalized: list[Any] = []
        for item in raw_spawn:
            if isinstance(item, str):
                if not item:
                    raise ValueError("spawn 敌种名不能为空字符串")
                normalized.append(item)
            elif isinstance(item, dict):
                name = item.get("name")
                pos = item.get("position")
                if not isinstance(name, str) or not name:
                    raise ValueError(
                        f"spawn dict 项缺少合法 'name' 字段: {item!r}"
                    )
                if "position" in item:
                    EventEngine._validate_position(pos, name)
                normalized.append(item)
            else:
                raise TypeError(
                    f"spawn 项必须是 str 或 dict, 得到 {type(item).__name__}: {item!r}"
                )
        return normalized

    @staticmethod
    def _validate_position(pos: Any, enemy_name: str) -> None:
        """校验 position 是恰好 2 个整数的列表。"""
        if not isinstance(pos, (list, tuple)) or len(pos) != 2:
            raise ValueError(
                f"敌种 {enemy_name!r} 的 position 必须是 [x, y] 两元素列表, 得到 {pos!r}"
            )
        if not all(isinstance(v, int) and not isinstance(v, bool) for v in pos):
            raise TypeError(
                f"敌种 {enemy_name!r} 的 position 必须是两个整数, 得到 {pos!r}"
            )

    # ---- 四类事件具体执行 ----

    def _run_combat(
        self, event_id: str, title: str, definition: dict
    ) -> EventResult:
        effect = definition["effect"]
        raw_spawn = effect.get("spawn", [])
        normalized = self._normalize_spawn(raw_spawn)
        return EventResult(
            event_id=event_id,
            title=title,
            kind="combat",
            message=effect.get("message", ""),
            spawn_request={"enemies": normalized},
            consumed=self._default_once(definition),
            flags_set=self._collect_top_level_flags(definition),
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
            consumed=self._default_once(definition),
            flags_set=self._collect_top_level_flags(definition),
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
            consumed=self._default_once(definition),
            flags_set=self._collect_top_level_flags(definition),
        )

    # check 属性名 -> PlayerCharacter 上实际属性的映射
    _CHECK_ATTR_MAP: dict[str, str] = {
        "attack": "attack",
        "strength": "strength",
        "ac": "ac",
        "hit_bonus": "hit_bonus",
        "damage_dice": "damage_dice",
    }

    def _run_check(
        self,
        event_id: str,
        title: str,
        definition: dict,
        trigger: PlayerCharacter | None,
    ) -> EventResult:
        dc = definition.get("dc", 10)
        attr = definition.get("attribute", "attack")
        if trigger is not None:
            mod = getattr(trigger, self._CHECK_ATTR_MAP.get(attr, attr), 0)
            if isinstance(mod, str):
                mod = 0
        else:
            mod = 0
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

        top_flags = self._collect_top_level_flags(definition)
        branch_flags = self._normalize_flag_list(branch.get("flag_set"))
        all_flags = top_flags + branch_flags

        return EventResult(
            event_id=event_id,
            title=title,
            kind="check",
            message=msg,
            heal=heal,
            damage=dmg,
            consumed=self._default_once(definition),
            flags_set=all_flags,
        )

    # ---- 便捷查询 ----

    @staticmethod
    def distance(
        pos1: tuple[int, int], pos2: tuple[int, int]
    ) -> int:
        """曼哈顿距离。"""
        return abs(pos1[0] - pos2[0]) + abs(pos1[1] - pos2[1])
