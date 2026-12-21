"""章节级 JSON 存档。

记录当前章节、角色状态、已触发调查点、已消灭敌人。战斗进行中禁止存档。

存档文件结构：
{
  "version": "0.1.0",
  "chapter": "chapter1",
  "timestamp": "2026-12-18T12:34:56",
  "characters": [ {...to_dict...}, ... ],
  "consumed_events": ["E_001", "E_002"],
  "defeated_enemies": [ {"kind": "杂兵", "seat": 1}, ... ]
}

由丁铭负责实现。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from game import config
from game.character import PlayerCharacter


DATA_SAVES_DIR = Path(__file__).resolve().parents[2] / "data" / "saves"


class SaveError(Exception):
    """存档相关错误的基类。"""


class SaveForbiddenError(SaveError):
    """禁止存档（例如战斗中）。"""


class SaveCorruptedError(SaveError):
    """存档损坏或字段缺失。"""


class SaveManager:
    """章节级 JSON 存档管理器。

    典型用法：
        sm = SaveManager()
        try:
            sm.save(slot=1, state=state, in_combat=False)
        except SaveForbiddenError:
            print("战斗中无法存档")

        state = sm.load(slot=1)
    """

    def __init__(self, *, save_dir: Path | str | None = None) -> None:
        self.save_dir = Path(save_dir) if save_dir else DATA_SAVES_DIR
        self.save_dir.mkdir(parents=True, exist_ok=True)

    # ---- 路径 ----

    def slot_path(self, slot: int) -> Path:
        return self.save_dir / f"slot_{int(slot)}.json"

    def slot_exists(self, slot: int) -> bool:
        return self.slot_path(slot).exists()

    def list_slots(self) -> list[int]:
        """列出已存在存档的 slot 编号（升序）。"""
        slots = [
            int(p.stem.replace("slot_", ""))
            for p in self.save_dir.glob("slot_*.json")
        ]
        return sorted(slots)

    # ---- 保存 ----

    def save(
        self,
        *,
        slot: int,
        chapter: str,
        characters: list[PlayerCharacter],
        consumed_events: set[str] | list[str],
        defeated_enemies: list[dict[str, Any]],
        in_combat: bool = False,
    ) -> Path:
        """写入 slot 存档。

        Args:
            slot: 档位编号。
            chapter: 当前章节 ID，如 "chapter1"。
            characters: 所有角色对象列表。
            consumed_events: 已触发的事件 ID。
            defeated_enemies: 已消灭敌人记录，每项至少含 kind 字段。
            in_combat: 是否处于战斗阶段。True 时抛 SaveForbiddenError。

        Returns:
            写入文件的 Path。
        """
        if in_combat:
            raise SaveForbiddenError("战斗阶段禁止存档")

        payload: dict[str, Any] = {
            "version": config.VERSION,
            "chapter": chapter,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "characters": [c.to_dict() for c in characters],
            "consumed_events": list(consumed_events),
            "defeated_enemies": list(defeated_enemies),
        }

        path = self.slot_path(slot)
        with path.open("w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        return path

    # ---- 加载 ----

    def load(self, slot: int) -> dict[str, Any]:
        """读取并返回完整的存档 payload dict。

        校验：必须有 version / chapter / characters 三个顶层字段；
        版本不匹配时仅告警（v1 宽松策略）。
        """
        path = self.slot_path(slot)
        if not path.exists():
            raise SaveCorruptedError(f"存档文件不存在：{path}")

        try:
            with path.open("r", encoding="utf-8") as f:
                data = json.load(f)
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            raise SaveCorruptedError(f"JSON 解析失败：{e}") from e

        for required in ("version", "chapter", "characters"):
            if required not in data:
                raise SaveCorruptedError(f"存档缺少字段：{required}")

        return data

    def load_characters(
        self, slot: int
    ) -> tuple[str, list[PlayerCharacter], list[str], list[dict[str, Any]]]:
        """便捷加载：返回 (chapter, characters, consumed_events, defeated_enemies)。"""
        data = self.load(slot)
        chars = [PlayerCharacter.from_dict(d) for d in data["characters"]]
        consumed = list(data.get("consumed_events", []))
        defeated = list(data.get("defeated_enemies", []))
        return data["chapter"], chars, consumed, defeated

    # ---- 按名称检索 ----

    def find_by_name(self, name: str) -> PlayerCharacter | None:
        """跨所有 slot 按角色名检索，命中返回角色，未命中返回 None。

        用于「读档入口」：同名加入时恢复对应角色；新名称则视为新玩家。
        slot 按升序扫描，返回第一个命中项。
        """
        for slot in self.list_slots():
            try:
                data = self.load(slot)
            except SaveCorruptedError:
                continue
            for char_data in data.get("characters", []):
                if char_data.get("name") == name:
                    return PlayerCharacter.from_dict(char_data)
        return None

    # ---- 删除 ----

    def delete(self, slot: int) -> bool:
        path = self.slot_path(slot)
        if path.exists():
            path.unlink()
            return True
        return False

    def __repr__(self) -> str:
        return f"<SaveManager dir={self.save_dir} slots={self.list_slots()}>"
